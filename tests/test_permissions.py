# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for leaving out buttons the credentials could never use."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.proxmoxve_custom.button import (
    PROXMOX_BUTTON_CLUSTER,
    PROXMOX_BUTTON_NODE,
    PROXMOX_BUTTON_VM,
    button_permitted,
)
from custom_components.proxmoxve_custom.const import ProxmoxCommand, ProxmoxType
from custom_components.proxmoxve_custom.permissions import (
    ProxmoxPrivilege,
    async_fetch_permissions,
    is_granted,
    is_granted_anywhere_below,
    update_privileges,
)

from .fake_api import api_error

# Shaped like `GET /access/permissions` for a token that may audit the whole
# cluster, control VM 100 and snapshot VM 101, and power-manage node pve1.
PERMISSIONS = {
    "/": {"Sys.Audit": 1, "VM.Audit": 1, "Datastore.Audit": 1},
    "/nodes/pve1": {"Sys.PowerMgmt": 1, "Sys.Audit": 1},
    "/vms/100": {"VM.PowerMgmt": 1, "VM.Audit": 1},
    "/vms/101": {"VM.Snapshot": 1, "VM.Audit": 1},
}


def _button(descriptions: tuple, key: ProxmoxCommand):  # noqa: ANN202
    """Return the button description with the given command."""
    return next(d for d in descriptions if d.key == key)


def test_a_grant_on_the_path_itself() -> None:
    """Test the plain case."""
    assert is_granted(PERMISSIONS, "/vms/100", "VM.PowerMgmt")
    assert not is_granted(PERMISSIONS, "/vms/101", "VM.PowerMgmt")


def test_a_grant_propagates_down() -> None:
    """Test a privilege on `/` or `/vms` covers every guest."""
    assert is_granted(PERMISSIONS, "/vms/999", "VM.Audit")
    assert is_granted({"/vms": {"VM.PowerMgmt": 1}}, "/vms/7", "VM.PowerMgmt")


def test_a_grant_does_not_propagate_up_or_sideways() -> None:
    """Test power on one node says nothing about another, or about `/`."""
    assert not is_granted(PERMISSIONS, "/nodes/pve2", "Sys.PowerMgmt")
    assert not is_granted(PERMISSIONS, "/", "Sys.PowerMgmt")


def test_zero_is_not_a_grant() -> None:
    """Verify that the absence of a privilege—the way the API indicates a denial—is, in fact, treated as a denial."""
    assert not is_granted({"/vms/100": {}}, "/vms/100", "VM.PowerMgmt")


def test_not_propagate_grant() -> None:
    """Check for the presence of the privilege—without propagation—where an explicit 0 is, in fact, a permission."""
    assert is_granted({"/vms/100": {"VM.PowerMgmt": 0}}, "/vms/100", "VM.PowerMgmt")


def test_not_propagate_is_not_a_grant() -> None:
    """Tests for permission failures regarding a non-propagated, higher-level permission."""
    assert not is_granted({"/": {"VM.PowerMgmt": 0}}, "/vms/100", "VM.PowerMgmt")


def test_non_propagated_parent_permission():
    """Verify that a non-propagated privilege applies only to its assigned path."""
    permissions = {"/vms": {"VM.PowerMgmt": 0}}
    assert is_granted(permissions, "/vms", "VM.PowerMgmt")
    assert not is_granted(permissions, "/vms/100", "VM.PowerMgmt")


def test_propagated_parent_permission():
    """Verify that a propagated privilege is inherited by descendant paths."""
    permissions = {"/": {"VM.PowerMgmt": 1}}
    assert is_granted(permissions, "/vms/100", "VM.PowerMgmt")


def test_mixed_permission_propagation():
    """Verify that propagated and non-propagated privileges coexist correctly."""
    permissions = {"/": {"VM.PowerMgmt": 1}, "/vms/100": {"VM.PowerMgmt": 0}}
    assert is_granted(permissions, "/vms/100", "VM.PowerMgmt")
    assert is_granted(permissions, "/vms/101", "VM.PowerMgmt")


def test_non_propagated_grant_anywhere_below():
    """Verify that a non-propagated privilege on a descendant is recognized."""
    permissions = {
        "/vms/100": {"VM.PowerMgmt": 0},
    }
    assert is_granted_anywhere_below(permissions, "/vms", "VM.PowerMgmt")


def test_non_propagated_grant_outside_subtree():
    """Verify that privileges outside the requested subtree are ignored."""
    permissions = {
        "/vms/100": {"VM.PowerMgmt": 0},
    }
    assert not is_granted_anywhere_below(permissions, "/nodes", "VM.PowerMgmt")


def test_anything_below_counts_for_the_bulk_actions() -> None:
    """Test power on one guest is enough for `startall` to do something."""
    assert is_granted_anywhere_below(PERMISSIONS, "/vms", "VM.PowerMgmt")
    assert not is_granted_anywhere_below(PERMISSIONS, "/vms", "Sys.PowerMgmt")
    assert not is_granted_anywhere_below({}, "/vms", "VM.PowerMgmt")


def test_vm_buttons_follow_the_guest_privileges() -> None:
    """Test each guest gets exactly the buttons its privileges allow."""
    start = _button(PROXMOX_BUTTON_VM, ProxmoxCommand.START)
    snapshot = _button(PROXMOX_BUTTON_VM, ProxmoxCommand.SNAPSHOT)

    assert button_permitted(PERMISSIONS, start, ProxmoxType.QEMU, 100)
    assert not button_permitted(PERMISSIONS, snapshot, ProxmoxType.QEMU, 100)
    assert not button_permitted(PERMISSIONS, start, ProxmoxType.LXC, 101)
    assert button_permitted(PERMISSIONS, snapshot, ProxmoxType.LXC, 101)


def test_node_buttons_tell_node_power_from_guest_power() -> None:
    """
    Test reboot needs Sys.PowerMgmt on the node, start-all VM.PowerMgmt on `/`.

    Sent without `vms`, Proxmox checks the bulk actions on `/` and refuses a
    grant on single guests, so those alone get no `Start all` button. A node
    the credentials may not reboot still gets one with the grant on `/`.
    """
    reboot = _button(PROXMOX_BUTTON_NODE, ProxmoxCommand.REBOOT)
    start_all = _button(PROXMOX_BUTTON_NODE, ProxmoxCommand.START_ALL)

    assert button_permitted(PERMISSIONS, reboot, ProxmoxType.Node, "pve1")
    assert not button_permitted(PERMISSIONS, reboot, ProxmoxType.Node, "pve2")
    assert not button_permitted(PERMISSIONS, start_all, ProxmoxType.Node, "pve2")
    assert button_permitted(
        {"/": {"VM.PowerMgmt": 1}}, start_all, ProxmoxType.Node, "pve2"
    )
    assert not button_permitted(
        {"/": {"Sys.Audit": 1}}, start_all, ProxmoxType.Node, "pve1"
    )


@pytest.mark.parametrize("command", [ProxmoxCommand.START_ALL, ProxmoxCommand.STOP_ALL])
def test_start_and_stop_all_need_the_grant_on_the_root(
    command: ProxmoxCommand,
) -> None:
    """Test a grant on `/vms` or on every guest is not enough for the bulk buttons."""
    button = _button(PROXMOX_BUTTON_NODE, command)

    assert not button_permitted(
        {"/vms": {"VM.PowerMgmt": 1}}, button, ProxmoxType.Node, "pve1"
    )
    # Proxmox checks `/` itself, so a grant there counts without Propagate.
    assert button_permitted(
        {"/": {"VM.PowerMgmt": 0}}, button, ProxmoxType.Node, "pve1"
    )
    assert button_permitted(
        {"/": {"VM.PowerMgmt": 1}}, button, ProxmoxType.Node, "pve1"
    )


def test_suspend_all_needs_config_disk_on_the_root() -> None:
    """Test `Suspend all` needs VM.PowerMgmt and VM.Config.Disk on `/`."""
    suspend_all = _button(PROXMOX_BUTTON_NODE, ProxmoxCommand.SUSPEND_ALL)

    assert not button_permitted(
        {"/": {"VM.PowerMgmt": 1}}, suspend_all, ProxmoxType.Node, "pve1"
    )
    assert button_permitted(
        {"/": {"VM.PowerMgmt": 1, "VM.Config.Disk": 1}},
        suspend_all,
        ProxmoxType.Node,
        "pve1",
    )


def test_hibernate_needs_config_disk_on_the_vm() -> None:
    """Test `Hibernate` suspends to disk, so it needs VM.Config.Disk as well."""
    hibernate = _button(PROXMOX_BUTTON_VM, ProxmoxCommand.HIBERNATE)
    power_only = {"/vms/100": {"VM.PowerMgmt": 1}}

    assert not button_permitted(power_only, hibernate, ProxmoxType.QEMU, 100)
    assert button_permitted(
        {"/vms/100": {"VM.PowerMgmt": 1, "VM.Config.Disk": 1}},
        hibernate,
        ProxmoxType.QEMU,
        100,
    )


def test_back_up_all_still_takes_a_grant_on_a_single_guest() -> None:
    """Test vzdump backs up what it may, so one guest is enough for `Back up all`."""
    backup_all = _button(PROXMOX_BUTTON_NODE, ProxmoxCommand.BACKUP_ALL)

    assert button_permitted(
        {"/vms/100": {"VM.Backup": 1}}, backup_all, ProxmoxType.Node, "pve1"
    )


def test_cluster_buttons_need_console_on_root() -> None:
    """Test arm/disarm are gated on Sys.Console at `/`, nothing less."""
    arm = _button(PROXMOX_BUTTON_CLUSTER, ProxmoxCommand.ARM_HA)

    assert not button_permitted(PERMISSIONS, arm, ProxmoxType.Proxmox, "cluster")
    assert button_permitted(
        {"/": {"Sys.Console": 1}}, arm, ProxmoxType.Proxmox, "cluster"
    )
    assert not button_permitted(
        {"/nodes/pve1": {"Sys.Console": 1}}, arm, ProxmoxType.Proxmox, "cluster"
    )


def test_unknown_permissions_gate_nothing() -> None:
    """Test buttons are all created when the permissions could not be read."""
    snapshot = _button(PROXMOX_BUTTON_VM, ProxmoxCommand.SNAPSHOT)

    assert button_permitted(None, snapshot, ProxmoxType.QEMU, 100)


def test_every_button_names_its_privilege() -> None:
    """Test no button slipped in without saying what it needs."""
    for descriptions in (
        PROXMOX_BUTTON_NODE,
        PROXMOX_BUTTON_VM,
        PROXMOX_BUTTON_CLUSTER,
    ):
        for description in descriptions:
            assert isinstance(description.privilege, ProxmoxPrivilege), description.key


async def test_fetch_permissions_reads_the_mapping(hass: HomeAssistant) -> None:
    """Test the API's answer is kept as path -> privilege -> 0/1."""
    proxmox = MagicMock()
    proxmox.request = AsyncMock(return_value=PERMISSIONS)

    assert await async_fetch_permissions(hass, proxmox) == PERMISSIONS
    proxmox.request.assert_awaited_once_with("GET", "access/permissions")


async def test_fetch_permissions_when_the_call_fails(hass: HomeAssistant) -> None:
    """Test a failed call yields None rather than an empty mapping - which would gate everything."""
    proxmox = MagicMock()
    proxmox.request = AsyncMock(side_effect=api_error(500, "boom", "no"))

    assert await async_fetch_permissions(hass, proxmox) is None


async def test_fetch_permissions_with_an_unexpected_answer(
    hass: HomeAssistant,
) -> None:
    """Test something that is not a mapping is treated as unknown."""
    proxmox = MagicMock()
    proxmox.request = AsyncMock(return_value=[{"vmid": 100}])

    with patch("custom_components.proxmoxve_custom.permissions.LOGGER"):
        assert await async_fetch_permissions(hass, proxmox) is None


@pytest.mark.parametrize(
    ("version", "privileges"),
    [
        ("9.0.6", ("Sys.Modify",)),
        ("9.2.30", ("Sys.Modify",)),
        ("8.4.1", ("Sys.Modify",)),
        ("9.2.31", ("Sys.Audit", "Sys.Modify")),
        ("9.3.1", ("Sys.Audit", "Sys.Modify")),
        ("10.0.0", ("Sys.Audit", "Sys.Modify")),
        # Not known: both count, and a refused read still raises the repair.
        (None, ("Sys.Audit", "Sys.Modify")),
        ("", ("Sys.Audit", "Sys.Modify")),
        ("unknown", ("Sys.Audit", "Sys.Modify")),
    ],
)
def test_the_privilege_that_reads_updates_depends_on_the_version(
    version: str | None, privileges: tuple[str, ...]
) -> None:
    """Test Sys.Audit lists pending updates only from pve-manager 9.2.31 on."""
    assert update_privileges(version) == privileges
