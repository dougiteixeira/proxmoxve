# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for how far sensor states are rounded before they are recorded (#816)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

from custom_components.proxmoxve_custom import DOMAIN
from custom_components.proxmoxve_custom.const import (
    CONF_SENSOR_ROUNDING,
    COORDINATORS,
    ROUNDING_DISPLAYED,
    ROUNDING_NONE,
    ROUNDING_WHOLE_PERCENT,
    ProxmoxType,
)

from .fake_api import NODE, FakeProxmox

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant.common import MockConfigEntry


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, rounding: str | None
) -> None:
    """Set the entry up with the given rounding option, or none at all."""
    options = {**entry.options}
    options.pop(CONF_SENSOR_ROUNDING, None)
    if rounding is not None:
        options[CONF_SENSOR_ROUNDING] = rounding
    hass.config_entries.async_update_entry(entry, options=options)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


def _state(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> str:
    """Return the state of the node sensor with the given key."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{NODE}_{key}"
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    return state.state


@pytest.mark.parametrize(
    ("rounding", "cpu"),
    [
        # An entry from before the option rounds as displayed.
        (None, "1.4"),
        (ROUNDING_DISPLAYED, "1.4"),
        (ROUNDING_WHOLE_PERCENT, "1"),
        (ROUNDING_NONE, "1.35"),
    ],
)
async def test_a_percentage_is_recorded_as_the_option_says(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    rounding: str | None,
    cpu: str,
) -> None:
    """
    Test the reported problem: usage in % was a new row on nearly every poll.

    Proxmox reports 1.35 % here; the sensor shows one decimal.
    """
    await _setup(hass, current_entry, rounding)

    assert _state(hass, current_entry, "cpu") == cpu


@pytest.mark.parametrize(
    "rounding", [None, ROUNDING_DISPLAYED, ROUNDING_WHOLE_PERCENT, ROUNDING_NONE]
)
async def test_a_size_is_rounded_to_the_step_it_shows(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    rounding: str | None,
) -> None:
    """
    Test memory, counted in bytes and shown in GB, keeps two decimals of GB.

    Home Assistant converts the unit without rounding, so the bytes are
    rounded to 10 MB. Whole percent leaves sizes as displayed.
    """
    await _setup(hass, current_entry, rounding)
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]
    in_gb = node.data.memory_used / 1e9

    state = float(_state(hass, current_entry, "memory_used"))

    if rounding == ROUNDING_NONE:
        assert state == pytest.approx(in_gb)
    else:
        assert state == round(in_gb, 2)
        assert state != pytest.approx(in_gb, abs=1e-6)
