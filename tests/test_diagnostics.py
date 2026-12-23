# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for what the diagnostics download leaves out."""

from aioproxmox.exceptions import ProxmoxAuthError, ProxmoxConnectionError
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.proxmoxve_custom.const import (
    CONF_CLUSTER_HOSTS,
    CONF_HA_ADMIN_PASSWORD,
    CONF_HA_ADMIN_REALM,
    CONF_HA_ADMIN_TOKEN_NAME,
    CONF_HA_ADMIN_USERNAME,
)
from custom_components.proxmoxve_custom.diagnostics import (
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
