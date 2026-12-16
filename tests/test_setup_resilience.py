# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for surviving an unreachable Proxmox and a Home Assistant shutdown."""

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from proxmoxer import AuthenticationError
from pytest_homeassistant.common import MockConfigEntry
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ReadTimeout

from custom_components.proxmoxve_custom.const import (
    CONF_HA_ADMIN_PASSWORD,
    CONF_HA_ADMIN_USERNAME,
    PROXMOX_HA_ADMIN_CLIENT,
    PROXMOX_PERMISSIONS,
)

from .fake_api import NODE, FakeProxmox


@pytest.mark.parametrize(
    "error",
    [RequestsConnectionError("host is down"), ReadTimeout("no answer in time")],
    ids=["connection_error", "read_timeout"],
)
async def test_unreachable_host_asks_to_be_retried(
    hass: HomeAssistant, current_entry: MockConfigEntry, error: Exception
) -> None:
    """
    Test a host that is down leaves the entry retrying rather than failed.

    An exception escaping async_setup_entry puts the entry in SETUP_ERROR,
    which Home Assistant never retries - the integration then stays dead until
    someone reloads it by hand, even after Proxmox comes back. A host that
    takes the connection and then does not answer is down as well, but
    requests reports it as a ReadTimeout, which is no ConnectionError.
    """
    with (
        patch(
            "proxmoxer.ProxmoxResource._request",
            side_effect=error,
        ),
        patch(
            "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
            return_value=None,
        ),
    ):
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_RETRY


async def test_a_login_without_an_answer_asks_to_be_retried(
    hass: HomeAssistant, current_entry: MockConfigEntry
) -> None:
    """Test a host that does not answer the password login in time is retried."""
    with patch(
        "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
        side_effect=ReadTimeout("no answer in time"),
    ):
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_RETRY


async def test_a_slow_permission_read_does_not_stop_setup(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test permissions that do not arrive in time are treated as not known."""
    fake_api.routes["access/permissions"] = ReadTimeout("no answer in time")

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    assert current_entry.runtime_data[PROXMOX_PERMISSIONS] is None


async def test_a_slow_optional_login_does_not_stop_setup(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the optional HA admin login may time out without costing the entry."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            CONF_HA_ADMIN_USERNAME: "root",
            CONF_HA_ADMIN_PASSWORD: "admin-secret",
        },
    )

    def login(*_: Any, password: str | None = None, **__: Any) -> None:
        """Answer the login of the entry itself, but not the optional one."""
        if password == "admin-secret":  # noqa: S105
            msg = "no answer in time"
            raise ReadTimeout(msg)

    with patch(
        "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens", side_effect=login
    ):
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    assert current_entry.runtime_data[PROXMOX_HA_ADMIN_CLIENT] is None


async def test_a_slow_ceph_read_does_not_stop_setup(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the probe for a Ceph cluster may time out without costing the entry."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            CONF_HA_ADMIN_USERNAME: "root",
            CONF_HA_ADMIN_PASSWORD: "admin-secret",
        },
    )
    fake_api.routes["cluster/ceph/status"] = ReadTimeout("no answer in time")

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    assert current_entry.runtime_data[PROXMOX_HA_ADMIN_CLIENT] is not None


async def test_reachable_host_sets_up(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the guard does not get in the way when the host answers."""
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED


async def test_shutdown_stops_the_coordinators(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the stop event stops refreshes from being scheduled.

    Each poll blocks an executor thread until Proxmox answers, and a thread
    cannot be cancelled, so a refresh starting late holds up shutdown.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    with patch.object(
        DataUpdateCoordinator, "async_shutdown", new=AsyncMock()
    ) as shutdown:
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await hass.async_block_till_done()

    assert shutdown.await_count > 0


async def test_a_host_not_issuing_tickets_yet_is_retried(
    hass: HomeAssistant, current_entry: MockConfigEntry
) -> None:
    """
    Test a login refused with anything but 401 leaves the entry retrying.

    During boot pveproxy answers before the ticket service does, and proxmoxer
    reports that with the same exception as a wrong password. Only a 401 is
    about the credentials; everything else is "not yet".
    """
    with patch(
        "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
        side_effect=AuthenticationError(
            "Couldn't authenticate user: x@pve to https://h/access/ticket code: 595"
        ),
    ):
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_RETRY


async def test_a_refused_password_asks_for_credentials(
    hass: HomeAssistant, current_entry: MockConfigEntry
) -> None:
    """Test a 401 at setup is still what reauthentication is for."""
    with patch(
        "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
        side_effect=AuthenticationError(
            "Couldn't authenticate user: x@pve to https://h/access/ticket code: 401"
        ),
    ):
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_ERROR


async def test_a_node_without_data_leaves_the_other_entities_alone(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Test a node without data does not take the platforms down with it.

    Reported upstream in #712: a node whose status read fails leaves its
    coordinator without data, and the device description then read a
    processor name that was never assigned. The UnboundLocalError came out
    of `device_info` while the platforms were being set up, so one node
    that could not be read cost the entry every entity it has - the
    cluster's and the other nodes' included.
    """
    # Listed by the cluster, so its coordinators are built - but its own
    # status read fails, which is what leaves the coordinator without data.
    del fake_api.routes[f"nodes/{NODE}/status"]

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    assert "model_processor" not in caplog.text
    assert "Error while setting up proxmoxve_custom platform" not in caplog.text
    # The sensor platform ran to the end: the node's failed-task sensor is
    # created from the same device description that used to raise.
    assert er.async_get(hass).async_get(f"sensor.node_{NODE}_failed_tasks") is not None
