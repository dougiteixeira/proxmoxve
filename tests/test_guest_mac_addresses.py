# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for linking QEMU and LXC devices by their configured MAC addresses."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from proxmoxer.core import ResourceException
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxmoxve_custom import DOMAIN
from custom_components.proxmoxve_custom.const import COORDINATORS
from custom_components.proxmoxve_custom.coordinator import parse_guest_mac_addresses

from .fake_api import NODE, FakeProxmox, lxc_status, qemu_status
from .test_setup_full import _setup


def test_parse_lxc_and_qemu_net_configs() -> None:
    """Test both LXC `hwaddr=` and QEMU `<model>=` / `macaddr=` formats."""
    lxc_cfg = {
        "net10": "name=eth10,bridge=vmbr0,hwaddr=BC:24:11:00:00:10,type=veth",
        "net0": "name=eth0,bridge=vmbr0,hwaddr=BC:24:11:00:00:00,ip=dhcp,type=veth",
        "net2": "name=eth2,bridge=vmbr1,hwaddr=bc:24:11:00:00:02,type=veth",
        "rootfs": "local-lvm:vm-100-disk-0,size=8G",
    }
    assert parse_guest_mac_addresses(lxc_cfg) == (
        "bc:24:11:00:00:00",
        "bc:24:11:00:00:02",
        "bc:24:11:00:00:10",
    )

    qemu_cfg = {
        "net0": "virtio=02:0F:0B:99:96:B7,bridge=vmbr0,firewall=1",
        "net1": "model=e1000,macaddr=02:0F:0B:99:96:B8,bridge=vmbr1",
        "scsi0": "local-lvm:vm-101-disk-0,size=32G",
    }
    assert parse_guest_mac_addresses(qemu_cfg) == (
        "02:0f:0b:99:96:b7",
        "02:0f:0b:99:96:b8",
    )


def test_parse_guest_mac_addresses_filters_invalid_and_duplicates() -> None:
    """Test loopback, broadcast, multicast, duplicates, and malformed inputs."""
    cfg = {
        "net0": "virtio=00:00:00:00:00:00,bridge=vmbr0",
        "net1": "virtio=FF:FF:FF:FF:FF:FF,bridge=vmbr0",
        "net2": "virtio=01:00:5E:00:00:01,bridge=vmbr0",
        "net3": "virtio=02:00:0a:01:02:03,bridge=vmbr0",
        "net4": "e1000=02:00:0A:01:02:03,bridge=vmbr1",
        "net5": "virtio=not-a-mac,bridge=vmbr0",
        "net_other": "virtio=02:00:0a:01:02:99",
        "net6": 42,
    }
    assert parse_guest_mac_addresses(cfg) == ("02:00:0a:01:02:03",)
    assert parse_guest_mac_addresses(None) == ()
    assert parse_guest_mac_addresses("nonsense") == ()
    assert parse_guest_mac_addresses([]) == ()


async def test_guest_devices_carry_their_mac_addresses(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test QEMU and LXC devices carry their configured MAC connections."""
    await _setup(hass, current_entry)
    dev_reg = dr.async_get(hass)
    entry_id = current_entry.entry_id

    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_LXC_100"), entry_id
    )
    assert vm is not None
    assert ct is not None
    assert vm.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:03")}
    assert ct.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:04")}


async def test_retry_after_failed_config_read_updates_guest_device_connections(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a successful `/config` retry adds MAC connections to existing devices."""
    original_qemu_cfg = fake_api.routes[f"nodes/{NODE}/qemu/101/config"]
    original_lxc_cfg = fake_api.routes[f"nodes/{NODE}/lxc/100/config"]
    fake_api.routes[f"nodes/{NODE}/qemu/101/config"] = ResourceException(
        500, "Internal Server Error", "Temporary failure"
    )
    fake_api.routes[f"nodes/{NODE}/lxc/100/config"] = ResourceException(
        500, "Internal Server Error", "Temporary failure"
    )

    await _setup(hass, current_entry)
    dev_reg = dr.async_get(hass)
    entry_id = current_entry.entry_id

    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_LXC_100"), entry_id
    )
    assert vm is not None
    assert ct is not None
    assert vm.connections == set()
    assert ct.connections == set()

    # Recover `/config` and refresh both coordinators.
    fake_api.routes[f"nodes/{NODE}/qemu/101/config"] = original_qemu_cfg
    fake_api.routes[f"nodes/{NODE}/lxc/100/config"] = original_lxc_cfg
    await current_entry.runtime_data[COORDINATORS]["qemu_101"].async_refresh()
    await current_entry.runtime_data[COORDINATORS]["lxc_100"].async_refresh()
    await hass.async_block_till_done()

    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_LXC_100"), entry_id
    )
    assert vm is not None
    assert ct is not None
    assert vm.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:03")}
    assert ct.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:04")}


async def test_guest_mac_changes_replace_stale_connections_on_refresh_and_reload(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test MAC changes drop stale addresses on refresh and across reload."""
    await _setup(hass, current_entry)
    dev_reg = dr.async_get(hass)
    entry_id = current_entry.entry_id

    # Change VM's MAC and remove container's NIC.
    fake_api.routes[f"nodes/{NODE}/qemu/101/config"] = {
        "net0": "virtio=02:00:0A:01:02:13,bridge=vmbr0",
    }
    fake_api.routes[f"nodes/{NODE}/lxc/100/config"] = {
        "rootfs": "local-lvm:vm-100-disk-0,size=8G",
    }
    await current_entry.runtime_data[COORDINATORS]["qemu_101"].async_refresh()
    await current_entry.runtime_data[COORDINATORS]["lxc_100"].async_refresh()
    await hass.async_block_till_done()

    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_LXC_100"), entry_id
    )
    assert vm is not None
    assert ct is not None
    assert vm.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:13")}
    assert ct.connections == set()

    # Change VM's MAC again and reload the config entry; old MAC must not remain.
    fake_api.routes[f"nodes/{NODE}/qemu/101/config"] = {
        "net0": "virtio=02:00:0A:01:02:23,bridge=vmbr0",
    }
    await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()

    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    assert vm is not None
    assert vm.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:23")}


async def test_temporary_config_read_failure_preserves_existing_mac_connections(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a temporary `/config` failure does not clear existing MAC connections."""
    await _setup(hass, current_entry)
    dev_reg = dr.async_get(hass)
    entry_id = current_entry.entry_id

    fake_api.routes[f"nodes/{NODE}/qemu/101/config"] = ResourceException(
        500, "Internal Server Error", "Temporary failure"
    )
    fake_api.routes[f"nodes/{NODE}/lxc/100/config"] = ResourceException(
        500, "Internal Server Error", "Temporary failure"
    )
    await current_entry.runtime_data[COORDINATORS]["qemu_101"].async_refresh()
    await current_entry.runtime_data[COORDINATORS]["lxc_100"].async_refresh()
    await hass.async_block_till_done()

    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_LXC_100"), entry_id
    )
    assert vm is not None
    assert ct is not None
    assert vm.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:03")}
    assert ct.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:04")}
    assert current_entry.runtime_data[COORDINATORS]["qemu_101"].data.mac_addresses == (
        "02:00:0a:01:02:03",
    )
    assert current_entry.runtime_data[COORDINATORS]["lxc_100"].data.mac_addresses == (
        "02:00:0a:01:02:04",
    )


async def test_retry_with_duplicate_mac_respects_sibling_collision_filtering(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a recovered guest config does not steal a MAC held by a sibling device."""
    fake_api.routes[f"nodes/{NODE}/lxc/100/config"] = ResourceException(
        500, "Internal Server Error", "Temporary failure"
    )

    await _setup(hass, current_entry)
    dev_reg = dr.async_get(hass)
    entry_id = current_entry.entry_id

    # LXC recovers with the same MAC already claimed by QEMU 101.
    fake_api.routes[f"nodes/{NODE}/lxc/100/config"] = {
        "net0": "name=eth0,bridge=vmbr0,hwaddr=02:00:0A:01:02:03,type=veth",
    }
    await current_entry.runtime_data[COORDINATORS]["lxc_100"].async_refresh()
    await hass.async_block_till_done()

    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_LXC_100"), entry_id
    )
    assert vm is not None
    assert ct is not None
    assert vm.id != ct.id
    assert vm.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:03")}
    assert ct.connections == set()


async def test_guest_device_shares_mac_connection_with_network_integration(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test an LXC device shares its MAC connection with a network integration."""
    unifi_entry = MockConfigEntry(domain="unifi", title="UniFi")
    unifi_entry.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    mac_connection = (dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:04")
    unifi_device = dev_reg.async_get_or_create(
        config_entry_id=unifi_entry.entry_id,
        connections={mac_connection},
        name="lxc-test-100",
    )

    await _setup(hass, current_entry)

    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{current_entry.entry_id}_LXC_100"), current_entry.entry_id
    )
    assert ct is not None
    assert mac_connection in ct.connections
    assert mac_connection in unifi_device.connections


async def test_stopped_guest_and_vm_without_agent_still_get_mac_connections(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test MAC connections work even when a guest is stopped or lacks guest agent."""
    vm_status = qemu_status(101, "vm-test-101", status="stopped")
    del vm_status["agent"]
    fake_api.routes[f"nodes/{NODE}/qemu/101/status/current"] = vm_status
    fake_api.routes[f"nodes/{NODE}/lxc/100/status/current"] = lxc_status(
        100, "lxc-test-100", status="stopped"
    )

    await _setup(hass, current_entry)

    dev_reg = dr.async_get(hass)
    entry_id = current_entry.entry_id
    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_LXC_100"), entry_id
    )
    assert vm is not None
    assert ct is not None
    assert vm.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:03")}
    assert ct.connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:0a:01:02:04")}


async def test_duplicate_guest_mac_does_not_fail_setup(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test two guests with the same MAC stay separate and do not break setup."""
    fake_api.routes[f"nodes/{NODE}/lxc/100/config"] = {
        "net0": "name=eth0,bridge=vmbr0,hwaddr=02:00:0A:01:02:03,type=veth",
    }

    await _setup(hass, current_entry)
    assert current_entry.state is ConfigEntryState.LOADED

    dev_reg = dr.async_get(hass)
    entry_id = current_entry.entry_id
    vm = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_QEMU_101"), entry_id
    )
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_LXC_100"), entry_id
    )
    assert vm is not None
    assert ct is not None
    assert vm.id != ct.id
    mac_sets = [
        {mac for kind, mac in dev.connections if kind == dr.CONNECTION_NETWORK_MAC}
        for dev in (vm, ct)
    ]
    assert mac_sets[0] & mac_sets[1] == set()
    assert mac_sets[0] or mac_sets[1]


async def test_failed_guest_config_read_leaves_device_without_mac(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a failing `/config` call does not break guest setup."""
    fake_api.routes[f"nodes/{NODE}/lxc/100/config"] = ResourceException(
        403, "Forbidden", "Permission check failed"
    )

    await _setup(hass, current_entry)
    assert current_entry.state is ConfigEntryState.LOADED

    dev_reg = dr.async_get(hass)
    ct = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{current_entry.entry_id}_LXC_100"), current_entry.entry_id
    )
    assert ct is not None
    assert ct.connections == set()
