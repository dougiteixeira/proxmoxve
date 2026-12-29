# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for what the diagnostics download leaves out."""

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from aioproxmox.exceptions import (
    ProxmoxAPIError,
    ProxmoxAuthError,
    ProxmoxConnectionError,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.proxmoxve_custom.const import (
    CONF_CLUSTER_HOSTS,
    CONF_DISKS_ENABLE,
    CONF_HA_ADMIN_PASSWORD,
    CONF_HA_ADMIN_REALM,
    CONF_HA_ADMIN_TOKEN_NAME,
    CONF_HA_ADMIN_USERNAME,
    PROXMOX_CLIENT,
    UNDEFINED,
)
from custom_components.proxmoxve_custom.diagnostics import (
    _coordinator_snapshot,
    _error_info,
    async_get_api_data_diagnostics,
    async_get_config_entry_diagnostics,
)

from .fake_api import FakeProxmox

REDACTED = "**REDACTED**"


async def test_every_credential_is_redacted(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the optional cluster HA admin credentials never reach the download.

    Only the primary host, user and password were redacted; the HA admin
    password went out in clear text.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            CONF_HA_ADMIN_USERNAME: "root",
            CONF_HA_ADMIN_TOKEN_NAME: "",
            CONF_HA_ADMIN_PASSWORD: "admin-secret",
            CONF_HA_ADMIN_REALM: "pam",
        },
    )
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    diagnostics = await async_get_config_entry_diagnostics(hass, current_entry)

    config = diagnostics["config_entry"]
    assert config[CONF_HOST] == REDACTED
    assert config[CONF_USERNAME] == REDACTED
    assert config[CONF_PASSWORD] == REDACTED
    assert config[CONF_HA_ADMIN_USERNAME] == REDACTED
    assert config[CONF_HA_ADMIN_PASSWORD] == REDACTED
    # The cluster's other addresses are the user's network, like the host.
    assert config[CONF_CLUSTER_HOSTS] == REDACTED
    assert "admin-secret" not in str(diagnostics)
    assert "secret" not in str(diagnostics["config_entry"])


async def test_a_refused_read_does_not_end_the_download(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test a revoked token or a lost connection is noted, not raised.

    Only API errors were caught, so the first read refused with 401 ended
    the whole download. The error goes in by its kind: its text names the
    host's URL, which the download redacts everywhere else.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    fake_api.routes["cluster/resources"] = ProxmoxAuthError(
        f"Couldn't authenticate to https://{current_entry.data[CONF_HOST]}:8006: Code 401"
    )
    fake_api.routes["nodes"] = ProxmoxConnectionError(
        f"Error connecting to https://{current_entry.data[CONF_HOST]}:8006"
    )

    api_data = await async_get_api_data_diagnostics(hass, current_entry)

    assert api_data["resources"] == {"error": "ProxmoxAuthError"}
    assert api_data["nodes"] == {"error": "ProxmoxConnectionError"}
    assert current_entry.data[CONF_HOST] not in str(api_data)


def test_error_info_redacts_forbidden_api_error() -> None:
    """Test 403 diagnostics hide the API message, which may contain a URL."""
    error = ProxmoxAPIError(403, "GET https://secret.invalid/nodes failed", "/nodes")

    assert _error_info(error) == {"error": "403 Forbidden: Permission check failed"}


def test_error_info_keeps_non_forbidden_api_error_text() -> None:
    """Test other Proxmox API errors retain useful diagnostic details."""
    error = ProxmoxAPIError(500, "API returned 500", "/nodes")

    assert _error_info(error) == {"error": str(error)}


@dataclass
class _Snapshot:
    """Small dataclass to exercise recursive coordinator snapshots."""

    values: object


def test_coordinator_snapshot_handles_nested_values_and_undefined() -> None:
    """Test dataclasses, dictionaries, sets and sequences become JSON-ready."""
    assert _coordinator_snapshot(_Snapshot({"items": (UNDEFINED, {"b", "a"})})) == {
        "values": {"items": ["undefined", ["a", "b"]]}
    }
    assert _coordinator_snapshot(_Snapshot) is _Snapshot


async def test_api_diagnostics_collects_partial_data_and_errors(
    hass: HomeAssistant, current_entry: MockConfigEntry
) -> None:
    """Test failures for individual API paths leave the rest of the dump intact."""
    client = MagicMock()
    proxmox = MagicMock()
    client.get_api_client.return_value = proxmox
    entry = SimpleNamespace(
        runtime_data={PROXMOX_CLIENT: client}, options={CONF_DISKS_ENABLE: True}
    )

    async def get_api(_proxmox: MagicMock, path: str) -> object:
        responses = {
            "cluster/resources": ProxmoxAPIError(403, "denied", "/cluster/resources"),
            "nodes": [{"node": "pve"}],
            "nodes/pve/qemu": [
                {"vmid": 101},
            ],
            "nodes/pve/qemu/101/snapshot": ProxmoxConnectionError("offline"),
            "nodes/pve/lxc": [{"vmid": 100}],
            "nodes/pve/lxc/100/snapshot": [{"name": "backup"}],
            "nodes/pve/storage": ProxmoxAuthError("denied"),
            "nodes/pve/disks/zfs": [{"name": "rpool"}],
            "nodes/pve/apt/update": ProxmoxConnectionError("offline"),
            "nodes/pve/apt/versions": [{"package": "pve-manager"}],
            "nodes/pve/disks/list": [{"devpath": "/dev/sda"}],
            "nodes/pve/disks/smart/?disk=/dev/sda": ProxmoxConnectionError("offline"),
        }
        response = responses[path]
        if isinstance(response, BaseException):
            raise response
        return response

    with patch(
        "custom_components.proxmoxve_custom.diagnostics.get_api", side_effect=get_api
    ):
        result = await async_get_api_data_diagnostics(hass, entry)

    node = result["nodes"]["pve"]
    assert result["resources"] == {"error": "403 Forbidden: Permission check failed"}
    assert node["qemu"][101]["backups"] == {"error": "ProxmoxConnectionError"}
    assert node["lxc"][100]["backups"] == [{"name": "backup"}]
    assert node["storage"] == {"error": "ProxmoxAuthError"}
    assert node["zfs"] == [{"name": "rpool"}]
    assert node["updates"] == {"error": "ProxmoxConnectionError"}
    assert node["versions"] == [{"package": "pve-manager"}]
    assert node["disks"]["/dev/sda"]["smart"] is None


async def test_api_diagnostics_handles_failed_node_and_disabled_disks(
    hass: HomeAssistant, current_entry: MockConfigEntry
) -> None:
    """Test node-list failure and disabled disk collection are represented."""
    client = MagicMock()
    client.get_api_client.return_value = MagicMock()
    entry = SimpleNamespace(
        runtime_data={PROXMOX_CLIENT: client}, options={CONF_DISKS_ENABLE: False}
    )

    async def get_api(_proxmox: MagicMock, path: str) -> object:
        if path == "cluster/resources":
            return
        if path == "nodes":
            message = "denied"
            raise ProxmoxAuthError(message)
        message = f"unexpected API request: {path}"
        raise AssertionError(message)

    with patch(
        "custom_components.proxmoxve_custom.diagnostics.get_api", side_effect=get_api
    ):
        result = await async_get_api_data_diagnostics(hass, entry)

    assert result["nodes"] == {"error": "ProxmoxAuthError"}


async def test_api_diagnostics_handles_outer_endpoint_failures_and_empty_results(
    hass: HomeAssistant, current_entry: MockConfigEntry
) -> None:
    """Test empty API lists and failures at node-level endpoints."""
    client = MagicMock()
    client.get_api_client.return_value = MagicMock()
    entry = SimpleNamespace(
        runtime_data={PROXMOX_CLIENT: client}, options={CONF_DISKS_ENABLE: False}
    )

    async def get_api(_proxmox: MagicMock, path: str) -> object:
        responses = {
            "cluster/resources": None,
            "nodes": [{"node": "pve"}],
            "nodes/pve/qemu": ProxmoxAuthError("denied"),
            "nodes/pve/lxc": ProxmoxConnectionError("offline"),
            "nodes/pve/storage": [],
            "nodes/pve/disks/zfs": ProxmoxAuthError("denied"),
            "nodes/pve/apt/update": [],
            "nodes/pve/apt/versions": ProxmoxConnectionError("offline"),
        }
        response = responses[path]
        if isinstance(response, BaseException):
            raise response
        return response

    with patch(
        "custom_components.proxmoxve_custom.diagnostics.get_api", side_effect=get_api
    ):
        result = await async_get_api_data_diagnostics(hass, entry)

    node = result["nodes"]["pve"]
    assert result["resources"] is None
    assert node["qemu"] == {"error": "ProxmoxAuthError"}
    assert node["lxc"] == {"error": "ProxmoxConnectionError"}
    assert node["zfs"] == {"error": "ProxmoxAuthError"}
    assert node["disks"]["info"].startswith("Disk information disabled")


async def test_api_diagnostics_handles_lxc_snapshot_and_disk_list_failures(
    hass: HomeAssistant,
) -> None:
    """Test backup and disk list errors are captured at their own level."""
    client = MagicMock()
    client.get_api_client.return_value = MagicMock()
    entry = SimpleNamespace(
        runtime_data={PROXMOX_CLIENT: client}, options={CONF_DISKS_ENABLE: True}
    )

    async def get_api(_proxmox: MagicMock, path: str) -> object:
        responses = {
            "cluster/resources": [],
            "nodes": [{"node": "pve"}],
            "nodes/pve/qemu": [],
            "nodes/pve/lxc": [{"vmid": 100}],
            "nodes/pve/lxc/100/snapshot": ProxmoxAuthError("denied"),
            "nodes/pve/storage": [],
            "nodes/pve/disks/zfs": [],
            "nodes/pve/apt/update": [],
            "nodes/pve/apt/versions": [],
            "nodes/pve/disks/list": ProxmoxConnectionError("offline"),
        }
        response = responses[path]
        if isinstance(response, BaseException):
            raise response
        return response

    with patch(
        "custom_components.proxmoxve_custom.diagnostics.get_api", side_effect=get_api
    ):
        result = await async_get_api_data_diagnostics(hass, entry)

    node = result["nodes"]["pve"]
    assert node["lxc"][100]["backups"] == {"error": "ProxmoxAuthError"}
    assert node["disks"] == {"error": "ProxmoxConnectionError"}
