# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Test the Proxmox VE config flow."""

from unittest.mock import patch

import proxmoxer
import pytest
from homeassistant.config_entries import (
    SOURCE_USER,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import selector
from proxmoxer.core import ResourceException
from pytest_homeassistant_custom_component.common import MockConfigEntry
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ConnectTimeout, SSLError

from custom_components.proxmoxve_custom import DOMAIN
from custom_components.proxmoxve_custom.config_flow import (
    SCHEMA_CLUSTER_HA_AUTH,
    SCHEMA_HOST_AUTH,
    SCHEMA_HOST_FULL,
)
from custom_components.proxmoxve_custom.const import (
    CONF_AUTO_DISCOVERY,
    CONF_DISKS_ENABLE,
    CONF_ENTITY_ID_PREFIX,
    CONF_ENTITY_ID_SCHEME,
    CONF_HA_ADMIN_PASSWORD,
    CONF_NODES,
    CONF_REALM,
    CONF_TOKEN_NAME,
    CONF_UPDATE_INTERVAL,
)

from .const import (
    CURRENT_ENTRY_DATA,
    CURRENT_ENTRY_VERSION,
    MOCK_GET_RESPONSE,
    USER_INPUT_OK,
    USER_INPUT_PORT_TOO_BIG,
    USER_INPUT_PORT_TOO_SMALL,
    USER_INPUT_SELECTION,
    USER_INPUT_USER_HOST,
)


@pytest.mark.parametrize(
    ("schema", "field"),
    [
        (SCHEMA_HOST_AUTH, CONF_PASSWORD),
        (SCHEMA_HOST_FULL, CONF_PASSWORD),
        (SCHEMA_CLUSTER_HA_AUTH, CONF_HA_ADMIN_PASSWORD),
    ],
)
def test_password_fields_use_password_selector(schema, field) -> None:
    """Test authentication secrets are displayed as password fields."""
    field_selector = next(
        value for key, value in schema.schema.items() if key.schema == field
    )
    assert isinstance(field_selector, selector.TextSelector)
    assert field_selector.config["type"] == selector.TextSelectorType.PASSWORD
    assert field_selector("secret") == "secret"


async def test_flow_ok(hass: HomeAssistant) -> None:
    """Test flow ok."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "host"

    with (
        patch("proxmoxer.ProxmoxResource.get", return_value=MOCK_GET_RESPONSE),
        patch(
            "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
            return_value=None,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input=USER_INPUT_USER_HOST,
        )

        assert result["step_id"] == "expose"
        assert result["type"] == FlowResultType.FORM
        assert "flow_id" in result

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input=USER_INPUT_SELECTION,
        )

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert "data" in result
        assert result["data"][CONF_HOST] == USER_INPUT_USER_HOST[CONF_HOST]


async def test_flow_accepts_a_realm_outside_the_pick_list(
    hass: HomeAssistant,
) -> None:
    """
    Test an LDAP or AD realm can still be typed in.

    The realm field offers pam and pve as a pick-list; anything else has to
    stay possible, and has to reach the entry as typed.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    with (
        patch("proxmoxer.ProxmoxResource.get", return_value=MOCK_GET_RESPONSE),
        patch(
            "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
            return_value=None,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={**USER_INPUT_USER_HOST, CONF_REALM: "ldap"},
        )
        assert result["step_id"] == "expose"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input=USER_INPUT_SELECTION,
        )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_REALM] == "ldap"


async def test_flow_port_small(hass: HomeAssistant) -> None:
    """Test if port number too small."""
    with patch(
        "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens", return_value=None
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
            data=USER_INPUT_PORT_TOO_SMALL,
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"][CONF_PORT] == "invalid_port"


async def test_flow_port_big(hass: HomeAssistant) -> None:
    """Test if port number too big."""
    with patch(
        "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens", return_value=None
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
            data=USER_INPUT_PORT_TOO_BIG,
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"][CONF_PORT] == "invalid_port"


async def test_flow_auth_error(hass: HomeAssistant) -> None:
    """Test errors in case username or password are incorrect."""
    with patch(
        "custom_components.proxmoxve_custom.ProxmoxClient.build_client",
        side_effect=proxmoxer.backends.https.AuthenticationError("mock msg"),
        return_value=None,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT_OK
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"][CONF_USERNAME] == "auth_error"


async def test_flow_cant_connect(hass: HomeAssistant) -> None:
    """Test errors in case the connection fails."""
    with patch(
        "custom_components.proxmoxve_custom.ProxmoxClient.build_client",
        side_effect=ConnectTimeout,
        return_value=None,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT_OK
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"][CONF_HOST] == "cant_connect"


async def test_flow_ssl_error(hass: HomeAssistant) -> None:
    """Test errors in case the SSL certificare is not present or is not valid or is expired."""
    with patch(
        "custom_components.proxmoxve_custom.ProxmoxClient.build_client",
        side_effect=SSLError,
        return_value=None,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT_OK
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"][CONF_VERIFY_SSL] == "ssl_rejection"


async def test_flow_unknown_exception(hass: HomeAssistant) -> None:
    """Test errors in case of an unknown exception occurs."""
    with patch(
        "custom_components.proxmoxve_custom.ProxmoxClient.build_client",
        side_effect=Exception,
        return_value=None,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
            data=USER_INPUT_OK,
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "general_error"


async def test_flow_already_configured(hass: HomeAssistant) -> None:
    """Test flow in case entry already configured."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=USER_INPUT_OK,
    )

    entry.add_to_hass(hass)

    with (
        patch("proxmoxer.ProxmoxResource.get", return_value=MOCK_GET_RESPONSE),
        patch(
            "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
            return_value=None,
        ),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
            data=USER_INPUT_USER_HOST,
        )

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "already_configured"


async def test_an_empty_selection_with_discovery_on_is_accepted(
    hass: HomeAssistant,
) -> None:
    """
    Test picking nothing and turning on discovery creates the entry.

    The node field was marked required in the form, so the form refused
    exactly the setup the switch is for - track everything, pick nothing.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    with (
        patch("proxmoxer.ProxmoxResource.get", return_value=MOCK_GET_RESPONSE),
        patch(
            "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
            return_value=None,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=USER_INPUT_USER_HOST
        )
        assert result["step_id"] == "expose"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_AUTO_DISCOVERY: True, CONF_ENTITY_ID_SCHEME: "extended"},
        )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_NODES] == []
    assert result["options"][CONF_AUTO_DISCOVERY] is True
    assert result["options"][CONF_ENTITY_ID_SCHEME] == "extended"
    assert result["options"][CONF_ENTITY_ID_PREFIX] == "pve"
    # What the advanced options offer later starts at its default.
    assert result["options"][CONF_UPDATE_INTERVAL] == 60


async def test_an_empty_selection_without_discovery_asks_for_a_node(
    hass: HomeAssistant,
) -> None:
    """Test nothing picked and discovery off is an error at the node field."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    with (
        patch("proxmoxer.ProxmoxResource.get", return_value=MOCK_GET_RESPONSE),
        patch(
            "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
            return_value=None,
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=USER_INPUT_USER_HOST
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_DISKS_ENABLE: False, CONF_ENTITY_ID_SCHEME: "standard"},
        )

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "expose"
        assert result["errors"] == {CONF_NODES: "nodes_required"}

        # Picking a node on the re-shown form goes through.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input=USER_INPUT_SELECTION
        )

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_NODES] == ["pve"]


@pytest.mark.parametrize(
    "host",
    [
        "https://pve.example.com",
        "https://pve.example.com:8006/",
        "https://pve.example.com:8006/#v1:0:18:4",
        "pve.example.com/",
    ],
)
async def test_flow_refuses_a_url_in_host(hass: HomeAssistant, host: str) -> None:
    """
    Test a URL in Host is refused on the field, before anything connects.

    proxmoxer took `https://pve...` for a host called `https`; behind a
    reverse proxy on 443, setup could only say "Unknown error".
    """
    with patch(
        "custom_components.proxmoxve_custom.ProxmoxClient.build_client"
    ) as build_client:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
            data=USER_INPUT_OK | {CONF_HOST: host},
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {CONF_HOST: "host_is_url"}
    build_client.assert_not_called()


async def test_reconfigure_refuses_a_url_in_host(hass: HomeAssistant) -> None:
    """Test reconfigure refuses a URL in Host the same way, and keeps the entry."""
    entry = MockConfigEntry(
        domain=DOMAIN, data=CURRENT_ENTRY_DATA, version=CURRENT_ENTRY_VERSION
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)

    with patch(
        "custom_components.proxmoxve_custom.ProxmoxClient.build_client"
    ) as build_client:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_HOST: "https://pve.example.com:8006/",
                CONF_PORT: 8006,
                CONF_USERNAME: CURRENT_ENTRY_DATA[CONF_USERNAME],
                CONF_REALM: CURRENT_ENTRY_DATA[CONF_REALM],
                CONF_PASSWORD: CURRENT_ENTRY_DATA[CONF_PASSWORD],
                CONF_VERIFY_SSL: True,
            },
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {CONF_HOST: "host_is_url"}
    build_client.assert_not_called()
    assert entry.data[CONF_HOST] == CURRENT_ENTRY_DATA[CONF_HOST]


async def test_flow_a_host_nobody_resolves_cannot_connect(hass: HomeAssistant) -> None:
    """Test a name that does not resolve is "Failed to connect", not "Unknown error"."""
    with patch(
        "custom_components.proxmoxve_custom.ProxmoxClient.build_client",
        side_effect=RequestsConnectionError("Failed to resolve 'pve.example.com'"),
        return_value=None,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT_OK
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"][CONF_HOST] == "cant_connect"


@pytest.mark.parametrize(
    ("raised", "errors"),
    [
        (SSLError("certificate verify failed"), {CONF_VERIFY_SSL: "ssl_rejection"}),
        (RequestsConnectionError("Failed to resolve"), {CONF_HOST: "cant_connect"}),
        (
            ResourceException(401, "Unauthorized", "invalid token value"),
            {CONF_USERNAME: "auth_error"},
        ),
    ],
)
async def test_a_token_setup_says_what_went_wrong(
    hass: HomeAssistant, raised: Exception, errors: dict[str, str]
) -> None:
    """
    Test a token's setup reports the certificate, the host or the secret.

    The token client was built without asking anything, and the first read
    came on the next step, where every failure was "Unknown error" (#762).
    """
    with patch("proxmoxer.ProxmoxResource.get", side_effect=raised):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_USER},
            data=USER_INPUT_OK | {CONF_TOKEN_NAME: "homeassistant"},
        )

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == errors
