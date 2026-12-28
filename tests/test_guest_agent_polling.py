# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""
Tests for asking the QEMU guest agent only when it can answer.

Proxmox answers every `agent/*` read with a 500 while the agent is not
enabled for the VM or the VM is not running, so polling a stopped VM's agent
only fills the Proxmox access log with failed requests.
"""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.typing import UNDEFINED
from pytest_homeassistant.common import MockConfigEntry

from custom_components.proxmoxve_custom import DOMAIN
from custom_components.proxmoxve_custom.const import COORDINATORS

from .fake_api import NODE, FakeProxmox, api_error, qemu_status
from .test_setup_full import _setup, _state

AGENT_PATH = f"nodes/{NODE}/qemu/101/agent/"


def _agent_reads(fake_api: FakeProxmox) -> list[str]:
    """Return the agent reads made for VM 101."""
    return [path for path in fake_api.paths() if path.startswith(AGENT_PATH)]


async def test_a_stopped_vm_is_not_asked_through_its_agent(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a stopped VM with the agent enabled gets no agent read, and says no."""
    fake_api.routes[f"nodes/{NODE}/qemu/101/status/current"] = qemu_status(
        101, "vm-test-101", status="stopped"
    )
    await _setup(hass, current_entry)

    assert _agent_reads(fake_api) == []
    data = current_entry.runtime_data[COORDINATORS]["qemu_101"].data
    assert data.agent_running is False


async def test_a_paused_vm_is_not_asked_through_its_agent(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test `status: running` alone is not enough: a paused VM's agent is frozen."""
    status = qemu_status(101, "vm-test-101")
    status["qmpstatus"] = "paused"
    fake_api.routes[f"nodes/{NODE}/qemu/101/status/current"] = status
    await _setup(hass, current_entry)

    assert _agent_reads(fake_api) == []
    data = current_entry.runtime_data[COORDINATORS]["qemu_101"].data
    assert data.agent_running is False


async def test_a_vm_without_the_agent_enabled_gets_no_agent_read_at_all(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the filesystem read is skipped too, not only the interfaces."""
    status = qemu_status(101, "vm-test-101")
    del status["agent"]
    fake_api.routes[f"nodes/{NODE}/qemu/101/status/current"] = status
    await _setup(hass, current_entry)

    assert _agent_reads(fake_api) == []


async def test_a_running_vm_with_its_agent_is_still_asked(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the guard leaves a reachable agent alone."""
    await _setup(hass, current_entry)

    reads = _agent_reads(fake_api)
    assert f"{AGENT_PATH}get-fsinfo" in reads
    assert f"{AGENT_PATH}network-get-interfaces" in reads
    data = current_entry.runtime_data[COORDINATORS]["qemu_101"].data
    assert data.agent_running is True


async def test_agent_sensors_are_created_when_first_poll_misses_the_agent(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test disk_used and ip_address are registered even if the first poll fails."""
    fsinfo_route = f"{AGENT_PATH}get-fsinfo"
    network_route = f"{AGENT_PATH}network-get-interfaces"
    fsinfo_ok = fake_api.routes[fsinfo_route]
    network_ok = fake_api.routes[network_route]
    agent_down = api_error(
        500, "Internal Server Error", "QEMU guest agent is not running"
    )
    fake_api.routes[fsinfo_route] = agent_down
    fake_api.routes[network_route] = agent_down

    await _setup(hass, current_entry)
    entry_id = current_entry.entry_id
    coordinator = current_entry.runtime_data[COORDINATORS]["qemu_101"]
    assert coordinator.data.agent_running is False
    assert coordinator.data.disk_used is UNDEFINED
    assert coordinator.data.ip_address is UNDEFINED

    registry = er.async_get(hass)
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_101_disk_used")
        is not None
    )
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_101_ip_address")
        is not None
    )
    assert (
        _state(hass, current_entry, f"{entry_id}_101_ip_address", "sensor").state
        == "unknown"
    )

    fake_api.routes[fsinfo_route] = fsinfo_ok
    fake_api.routes[network_route] = network_ok
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.data.agent_running is True
    assert coordinator.data.disk_used == 12_000_000_000
    assert (
        _state(hass, current_entry, f"{entry_id}_101_ip_address", "sensor").state
        == "192.0.2.10"
    )


async def test_agent_sensors_are_not_created_without_the_agent_configured(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test disk_used and ip_address stay absent when the VM has no agent."""
    status = qemu_status(101, "vm-test-101")
    del status["agent"]
    fake_api.routes[f"nodes/{NODE}/qemu/101/status/current"] = status

    await _setup(hass, current_entry)
    entry_id = current_entry.entry_id
    data = current_entry.runtime_data[COORDINATORS]["qemu_101"].data
    assert data.agent_running is UNDEFINED

    registry = er.async_get(hass)
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_101_disk_used")
        is None
    )
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_101_ip_address")
        is None
    )


async def test_agent_sensors_are_not_created_when_the_agent_read_is_refused(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test 403 leaves agent_running UNDEFINED so agent sensors are not created."""
    forbidden = api_error(403, "Forbidden", "Permission check failed")
    fake_api.routes[f"{AGENT_PATH}get-fsinfo"] = forbidden
    fake_api.routes[f"{AGENT_PATH}network-get-interfaces"] = forbidden

    await _setup(hass, current_entry)
    entry_id = current_entry.entry_id
    data = current_entry.runtime_data[COORDINATORS]["qemu_101"].data
    assert data.agent_running is UNDEFINED

    registry = er.async_get(hass)
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_101_disk_used")
        is None
    )
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_101_ip_address")
        is None
    )
