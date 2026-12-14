# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for the disk health problem sensor."""

import pytest
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache_with_extra_data,
)

from custom_components.proxmoxve_custom.const import COORDINATORS, ProxmoxType
from custom_components.proxmoxve_custom.coordinator import shared_resources

from .fake_api import NODE, FakeProxmox
from .test_setup_full import _setup, _state


async def test_disk_health_transitions(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a controller without health reporting, then loss and recovery."""
    drive = fake_api.routes[f"nodes/{NODE}/disks/list"][0]
    drive["health"] = "UNKNOWN"
    await _setup(hass, current_entry)
    (disk,) = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Disk}_{NODE}"]
    uid = f"{current_entry.entry_id}_{NODE}_{drive['wwn']}_health"

    assert _state(hass, current_entry, uid, "binary_sensor").state == STATE_OFF
    for health, expected in (
        ("unknown", STATE_OFF),
        ("OK", STATE_OFF),
        ("UNKNOWN", STATE_ON),
        ("UNKNOWN", STATE_ON),
        ("PASSED", STATE_OFF),
        ("FAILED", STATE_ON),
        ("UNKNOWN", STATE_ON),
        ("OK", STATE_OFF),
    ):
        drive["health"] = health
        shared_resources(hass, current_entry).forget()
        await disk.async_refresh()
        state = _state(hass, current_entry, uid, "binary_sensor")
        assert state.state == expected
        assert state.attributes["health"] == health


@pytest.mark.parametrize(
    ("initial", "expected"),
    [("UNKNOWN", STATE_OFF), ("PASSED", STATE_ON), ("FAILED", STATE_ON)],
)
async def test_disk_health_after_reload(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    initial: str,
    expected: str,
) -> None:
    """Test that a reload with UNKNOWN preserves whether health was ever reported."""
    drive = fake_api.routes[f"nodes/{NODE}/disks/list"][0]
    drive["health"] = initial
    await _setup(hass, current_entry)
    uid = f"{current_entry.entry_id}_{NODE}_{drive['wwn']}_health"
    drive["health"] = "UNKNOWN"
    await hass.config_entries.async_reload(current_entry.entry_id)
    await hass.async_block_till_done()
    assert _state(hass, current_entry, uid, "binary_sensor").state == expected


@pytest.mark.parametrize("same_disk", [True, False])
async def test_disk_health_restored_at_startup(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    *,
    same_disk: bool,
) -> None:
    """Test that a different disk reusing an entity ID starts with no history."""
    drive = fake_api.routes[f"nodes/{NODE}/disks/list"][0]
    drive["health"] = "UNKNOWN"
    uid = f"{current_entry.entry_id}_{NODE}_{drive['wwn']}_health"
    previous = State("binary_sensor.disk_pve_samsung_ssd_870_health", STATE_OFF)
    mock_restore_cache_with_extra_data(
        hass, [(previous, {"reporting_disk": uid if same_disk else "old_disk"})]
    )
    await _setup(hass, current_entry)
    state = _state(hass, current_entry, uid, "binary_sensor")
    assert state.state == (STATE_ON if same_disk else STATE_OFF)
