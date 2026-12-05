# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for the failed-tasks sensor state published by Home Assistant."""

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import typing as ha_typing
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proxmoxve_custom import (
    binary_sensor,
    const,
    coordinator,
    diagnostics,
    models,
    sensor,
    update,
)

from .fake_api import NODE, FakeProxmox


def test_modules_share_home_assistant_undefined() -> None:
    """Use Home Assistant's sentinel consistently across all consumers."""
    try:
        expected = ha_typing.Undefined
    except AttributeError:
        expected = ha_typing.UNDEFINED

    for module in (
        const,
        coordinator,
        models,
        sensor,
        binary_sensor,
        update,
        diagnostics,
    ):
        assert module.UNDEFINED is expected


@pytest.mark.parametrize("task_status", ["OK", "error"], ids=["no-failures", "failure"])
async def test_failed_tasks_state(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    task_status: str,
) -> None:
    """Test the serialized count and details for successful and failed tasks."""
    finished = datetime.now(ZoneInfo(hass.config.time_zone))
    started = finished - timedelta(minutes=1)
    fake_api.routes[f"nodes/{NODE}/tasks"] = [
        {
            "type": "vzdump",
            "status": task_status,
            "starttime": int(started.timestamp()),
            "endtime": int(finished.timestamp()),
        }
    ]
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get(f"sensor.node_{NODE}_failed_tasks")
    assert state is not None
    payload = json.loads(json_dumps(state.as_dict()))
    attrs = payload["attributes"]
    if task_status == "OK":
        assert payload["state"] == "0"
        assert attrs["recent_failures"] == []
        assert attrs["last_failure_time"] is None
        return

    assert payload["state"] == "1"
    assert attrs["recent_failures"] == [
        {
            "type": "vzdump",
            "status": "error",
            "starttime": started.strftime("%Y-%m-%d %H:%M:%S"),
            "endtime": finished.strftime("%Y-%m-%d %H:%M:%S"),
        }
    ]
    assert attrs["last_failure_time"] == finished.strftime("%Y-%m-%d %H:%M:%S")
