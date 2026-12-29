# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for moving to another node of the cluster when the configured one is gone."""

import asyncio
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from aioproxmox import ProxmoxHTTPAuth, ProxmoxVE
from aioproxmox.exceptions import ProxmoxAPIError, ProxmoxAuthError, ProxmoxSSLError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.proxmoxve_custom import _domain_of
from custom_components.proxmoxve_custom.api import (
    ProxmoxClient,
    log_in_on_another_node,
    login_refused_everywhere,
    post_api_command,
)
from custom_components.proxmoxve_custom.const import (
    CONF_CLUSTER_HOSTS,
    CONF_HA_ADMIN_PASSWORD,
    CONF_HA_ADMIN_REALM,
    CONF_HA_ADMIN_TOKEN_NAME,
    CONF_HA_ADMIN_USERNAME,
    CONF_TOKEN_NAME,
    COORDINATORS,
    PROXMOX_CLIENT,
    PROXMOX_HA_ADMIN_CLIENT,
    ProxmoxCommand,
    ProxmoxType,
)
from custom_components.proxmoxve_custom.coordinator import shared_resources

from .fake_api import (
    NODE,
    FakeProxmox,
    api_error,
    connection_refused,
    ssl_rejection,
)

CONFIGURED = "192.168.10.101"
LEARNED = ("192.0.2.10", "192.0.2.11")


async def test_learned_hosts_come_after_the_configured_one(
    hass: HomeAssistant, fake_api: FakeProxmox
) -> None:
    """Test the configured host stays first and repeats are dropped."""
    client = ProxmoxClient(
        hass,
        host=CONFIGURED,
        user="homeassistant",
        password="secret",  # noqa: S106 - invented
        token_name="homeassistant",  # noqa: S106 - not a secret
        realm="pve",
        verify_ssl=False,
    )
    await client.build_client()

    client.learn_hosts([*LEARNED, CONFIGURED, LEARNED[0], "", None])  # type: ignore[list-item]

    assert client.hosts == (CONFIGURED, *LEARNED)
    assert client.host == CONFIGURED


async def test_client_host_properties_fall_back_before_build(
    hass: HomeAssistant,
) -> None:
    """Test host and membership properties work before API construction."""
    client = ProxmoxClient(
        hass,
        host=CONFIGURED,
        user="homeassistant",
        password="secret",  # noqa: S106 - invented
        verify_ssl=False,
        fallback_hosts=["", None, *LEARNED],  # type: ignore[list-item]
    )

    assert client.host == CONFIGURED
    assert client.hosts == (CONFIGURED, *LEARNED)


async def test_login_refusal_filter_and_cached_walk(hass: HomeAssistant) -> None:
    """Test only password ticket refusals on fallback hosts start or reuse a walk."""
    client = ProxmoxClient(
        hass,
        host=CONFIGURED,
        user="homeassistant",
        password="secret",  # noqa: S106 - invented
        verify_ssl=False,
        fallback_hosts=LEARNED,
    )
    proxmox = ProxmoxVE(
        None,
        CONFIGURED,
        user="homeassistant@pve",
        password="secret",  # noqa: S106 - invented
        verify_ssl=False,
    )
    proxmox.learn_hosts(list(LEARNED))
    # Other API errors, non-401 auth errors and OTP cannot cause a walk.
    assert not await log_in_on_another_node(
        proxmox, ProxmoxAPIError(401, "Unauthorized", "version")
    )
    assert not await log_in_on_another_node(proxmox, ProxmoxAuthError("Code 595"))
    assert not login_refused_everywhere(proxmox)

    proxmox.auth.otp = "123456"
    assert not await log_in_on_another_node(proxmox, ProxmoxAuthError("Code 401"))
    proxmox.auth.otp = None
    proxmox._host_index = 1  # noqa: SLF001 - position the test client on a fallback

    async def accepted(_proxmox) -> bool:
        return True

    with patch(
        "custom_components.proxmoxve_custom.api._next_node_taking_the_login",
        new=AsyncMock(side_effect=accepted),
    ) as walk:
        assert await log_in_on_another_node(proxmox, ProxmoxAuthError("Code 401"))
        # All coordinators seeing the same refusal share the latest walk.
        assert await log_in_on_another_node(proxmox, ProxmoxAuthError("Code 401"))
        walk.assert_awaited_once_with(proxmox)

    assert not login_refused_everywhere(proxmox)
    # Keep this client use explicit: its host list is the configured host first.
    assert client.hosts == (CONFIGURED, *LEARNED)


async def test_standalone_membership_replaces_persisted_cluster_peers(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test retired peers disappear from both the live client and next-start cache."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    fake_api.routes["cluster/status"] = [
        {"type": "node", "name": NODE, "ip": CONFIGURED, "local": 1, "online": 1}
    ]

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == (CONFIGURED,)
    assert current_entry.data[CONF_CLUSTER_HOSTS] == []


async def test_a_standalone_server_set_up_by_name_is_not_learned_again(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the reported problem: a server switched off held the start twice (#795).

    A standalone server lists only itself, by its address. Set up by name,
    that address looked like a second host and was learned as a fallback
    for the same machine, so a start with the server off waited out the
    connect timeout on the name and then once more on the address.
    """
    hass.config_entries.async_update_entry(
        current_entry, data={**current_entry.data, **FQDN_ENTRY}
    )
    fake_api.routes["cluster/status"] = [
        {"type": "node", "name": NODE, "ip": "192.0.2.10", "local": 1, "online": 1}
    ]

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == ("pve.example.com",)
    assert not current_entry.data.get(CONF_CLUSTER_HOSTS)


@pytest.mark.parametrize("status", [[], None, {}, [{"type": "cluster"}], [None]])
async def test_unusable_membership_preserves_persisted_peers(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    status: object,
) -> None:
    """Test missing membership is not interpreted as removal of cached peers."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    fake_api.routes["cluster/status"] = status

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == (CONFIGURED, *LEARNED)
    assert current_entry.data[CONF_CLUSTER_HOSTS] == list(LEARNED)


async def test_failed_membership_read_preserves_persisted_peers(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test an inaccessible endpoint leaves the startup fallback cache intact."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    del fake_api.routes["cluster/status"]

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == (CONFIGURED, *LEARNED)
    assert current_entry.data[CONF_CLUSTER_HOSTS] == list(LEARNED)


async def test_the_cluster_stays_in_home_assistant_when_the_host_goes(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the reported problem: one host down took the whole cluster out.

    Everything goes through the configured host's pveproxy. Once it is
    gone, the API object moves to a node it learned from `cluster/status`
    and the coordinators keep reading - they all hold that one object, so
    the move reaches every one of them.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == (CONFIGURED, "192.0.2.10", "192.0.2.11")
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]
    assert node.proxmox is client.get_api_client()

    fake_api.dead_hosts.add(CONFIGURED)
    seen_before = len(fake_api.hosts_seen)
    await node.async_refresh()

    assert node.last_update_success
    assert client.host == "192.0.2.10"
    # The read, then the host asked whether it is really gone - a failed
    # read alone is no proof, since a path may name a node that is down
    # rather than the host itself. From there on, the fallback answers.
    tried = fake_api.hosts_seen[seen_before:]
    assert tried[:2] == [CONFIGURED, CONFIGURED]
    assert set(tried[2:]) == {"192.0.2.10"}


async def test_a_second_coordinator_finds_the_switch_done(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the next poll after a switch goes to the fallback straight away."""
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    coordinators = current_entry.runtime_data[COORDINATORS]
    node = coordinators[f"{ProxmoxType.Node}_{NODE}"]
    lxc = coordinators[f"{ProxmoxType.LXC}_100"]

    fake_api.dead_hosts.add(CONFIGURED)
    await node.async_refresh()
    seen_before = len(fake_api.hosts_seen)
    await lxc.async_refresh()

    assert lxc.last_update_success
    assert set(fake_api.hosts_seen[seen_before:]) == {"192.0.2.10"}


async def test_without_any_other_node_the_failure_is_reported(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a single node that goes away still fails the update, as before."""
    del fake_api.routes["cluster/status"]
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == (CONFIGURED,)
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]

    fake_api.dead_hosts.add(CONFIGURED)
    await node.async_refresh()

    assert not node.last_update_success
    assert client.host == CONFIGURED


async def test_nothing_else_answering_leaves_the_configured_host(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the original failure stands when no other node answers either."""
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]

    fake_api.dead_hosts.update((CONFIGURED, *LEARNED))
    seen_before = len(fake_api.hosts_seen)
    await node.async_refresh()

    assert not node.last_update_success
    assert client.host == CONFIGURED
    # Each of the others was asked, by its own address: the client did not
    # have to move to one to find out that it is not there.
    assert set(fake_api.hosts_seen[seen_before:]) == {CONFIGURED, *LEARNED}


async def test_a_command_goes_again_where_the_connection_was_never_made(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test a button pressed while the host refuses still does what it says.

    A port that refuses took nothing: the command cannot have arrived, so
    sending it to the node the client moved to runs it once.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    entity = SimpleNamespace(hass=hass, config_entry=current_entry)

    fake_api.dead_hosts.add(CONFIGURED)
    await post_api_command(
        entity,
        proxmox_client=client,
        api_category=ProxmoxType.QEMU,
        command=ProxmoxCommand.SHUTDOWN,
        node=NODE,
        vm_id=101,
    )

    assert client.host == LEARNED[0]
    assert fake_api.paths("POST") == [f"nodes/{NODE}/qemu/101/status/shutdown"]


async def test_a_command_that_may_have_arrived_is_not_sent_twice(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test a command the host took and never answered is reported, not repeated.

    A timeout says nothing about how far the request got. The guest may be
    shutting down already, and a second shutdown - or a second backup - is
    worse than an error. The client still moves, so pressing again works.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    entity = SimpleNamespace(hass=hass, config_entry=current_entry)

    async def shutdown() -> None:
        await post_api_command(
            entity,
            proxmox_client=client,
            api_category=ProxmoxType.QEMU,
            command=ProxmoxCommand.SHUTDOWN,
            node=NODE,
            vm_id=101,
        )

    fake_api.silent_hosts.add(CONFIGURED)
    with pytest.raises(HomeAssistantError, match="Timeout"):
        await shutdown()

    assert client.host == LEARNED[0]
    assert fake_api.paths("POST") == []

    await shutdown()

    assert fake_api.paths("POST") == [f"nodes/{NODE}/qemu/101/status/shutdown"]


async def test_the_entry_remembers_the_cluster_for_the_next_start(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the addresses read from `cluster/status` are kept in the entry."""
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.data[CONF_CLUSTER_HOSTS] == list(LEARNED)


async def test_the_same_nodes_in_another_order_change_nothing(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the entry is not rewritten because the cluster listed its nodes anew.

    `cluster/status` names the nodes in a different order from one call to
    the next. Taken as it came, that reshuffled the hosts the client tries
    and wrote the entry again at every start, for a cluster that had not
    changed at all.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    cluster, *nodes = fake_api.routes["cluster/status"]
    fake_api.routes["cluster/status"] = [cluster, *reversed(nodes)]

    with patch.object(
        hass.config_entries,
        "async_update_entry",
        wraps=hass.config_entries.async_update_entry,
    ) as update_entry:
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == (CONFIGURED, *LEARNED)
    assert not [call for call in update_entry.call_args_list if "data" in call.kwargs]


async def test_a_start_while_the_configured_host_is_down(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the reported problem: a restart took the entry out until the node was back.

    The fallback was learned from `cluster/status` once a connection stood,
    and was forgotten with the session. Home Assistant restarting while the
    configured node is down - a rack rebuild, in the report - then had
    nowhere to go, because setup begins against the configured host and
    nothing else was known.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    fake_api.dead_hosts.add(CONFIGURED)

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.host == LEARNED[0]
    # Still the configured host's entry; it is where setup goes again once
    # the node is back, and nothing was rewritten behind the user's back.
    assert current_entry.data[CONF_HOST] == CONFIGURED


async def test_a_start_with_nothing_remembered_waits_as_before(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a host that is down and no known cluster still leaves setup retrying."""
    fake_api.dead_hosts.add(CONFIGURED)

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_RETRY


async def test_a_token_start_while_the_configured_host_is_down(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the other credential kind gets to another node as well.

    A token is not logged in, so what meets the dead host is the `version`
    read that stands in for the login - inside `request()`, which moves to
    another node itself once it knows of one.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            CONF_TOKEN_NAME: "homeassistant",
            CONF_CLUSTER_HOSTS: list(LEARNED),
        },
    )
    fake_api.dead_hosts.add(CONFIGURED)

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.host == LEARNED[0]


async def test_a_login_that_meets_a_dead_host_moves_on(
    hass: HomeAssistant, fake_api: FakeProxmox
) -> None:
    """
    Test the password login is given the failover it does not have itself.

    A token is proved with `version` through `request()`, which moves to
    another node on its own. The login does not go through it, so a
    password setup would sit on the dead host although the cluster was
    known.
    """
    client = ProxmoxClient(
        hass,
        host=CONFIGURED,
        user="homeassistant",
        password="secret",  # noqa: S106 - invented
        realm="pve",
        verify_ssl=False,
        fallback_hosts=LEARNED,
    )
    logged_in: list[str] = []

    # The fake already replaced the login with one that does nothing; this
    # one answers for the host it is pointed at.
    async def login(**_kwargs: Any) -> None:
        auth = built[-1].auth
        logged_in.append(auth.base_url)
        if CONFIGURED in auth.base_url:
            raise connection_refused(CONFIGURED)

    built: list[Any] = []
    real_init = ProxmoxVE.__init__

    def remember(self: Any, *args: Any, **kwargs: Any) -> None:
        real_init(self, *args, **kwargs)
        self.auth._get_new_tokens = login  # noqa: SLF001
        built.append(self)

    with patch.object(ProxmoxVE, "__init__", remember):
        await client.build_client()

    assert client.host == LEARNED[0]
    assert CONFIGURED in logged_in[0]
    assert LEARNED[0] in logged_in[-1]


@pytest.mark.parametrize("refusal", ["login_refusing_hosts", "login_failing_hosts"])
async def test_a_fallback_that_turns_the_login_down_is_passed_over(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    refusal: str,
) -> None:
    """
    Test the start goes on to the next node when a fallback refuses the login.

    A `pam` password is set per node, so a fallback may turn down what the
    configured host would take, and a node may answer 503 instead.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    fake_api.dead_hosts.add(CONFIGURED)
    getattr(fake_api, refusal).add(LEARNED[0])

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.host == LEARNED[1]
    assert fake_api.logins[:3] == [CONFIGURED, *LEARNED]


async def test_no_fallback_taking_the_login_leaves_the_start_retrying(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test fallbacks that all refuse the login do not ask for new credentials.

    The form for them logs in on the configured host, which is away; asking
    would end the retries over a question that cannot be answered yet.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    fake_api.dead_hosts.add(CONFIGURED)
    fake_api.login_refusing_hosts.update(LEARNED)

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.config_entries.flow.async_progress()
    # Each node once.
    assert sorted(fake_api.logins) == sorted([CONFIGURED, *LEARNED])


async def test_a_password_the_configured_host_refuses_asks_for_a_new_one(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a refusal by the configured host itself still asks, other nodes known."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    fake_api.login_refusing_hosts.add(CONFIGURED)

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]
    assert flows[0]["context"]["entry_id"] == current_entry.entry_id
    assert fake_api.logins == [CONFIGURED]


def _age_the_ticket(client: ProxmoxClient) -> None:
    """Let the ticket run out, as after more than two hours without a node."""
    client.get_api_client().auth.birth_time = time.monotonic() - 7200  # type: ignore[attr-defined]


@pytest.mark.parametrize("refusal", ["login_refusing_hosts", "login_failing_hosts"])
async def test_a_running_session_passes_a_refusing_fallback_over(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    refusal: str,
) -> None:
    """
    Test the login after the move goes on to the next node, as at the start.

    The library moves to the first node that answers and logs in there. A
    refusal on that node is no reason to ask for new credentials while
    another node takes them.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]
    fake_api.dead_hosts.add(CONFIGURED)
    getattr(fake_api, refusal).add(LEARNED[0])
    _age_the_ticket(client)
    fake_api.logins.clear()

    await node.async_refresh()
    await hass.async_block_till_done()

    assert node.last_update_success
    assert client.host == LEARNED[1]
    assert fake_api.logins[0] == CONFIGURED
    assert LEARNED[0] in fake_api.logins
    assert not hass.config_entries.flow.async_progress()


async def test_no_node_taking_the_login_asks_once_per_node(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test refusals everywhere end in the question, each node walked once.

    Every coordinator meets the refusal in the same poll; one walks the
    cluster and the others take its outcome, so a node logs the failed
    login once and not once per coordinator.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    coordinators = current_entry.runtime_data[COORDINATORS]
    node = coordinators[f"{ProxmoxType.Node}_{NODE}"]
    lxc = coordinators[f"{ProxmoxType.LXC}_100"]
    fake_api.dead_hosts.add(CONFIGURED)
    fake_api.login_refusing_hosts.update(LEARNED)
    _age_the_ticket(client)
    fake_api.logins.clear()

    await asyncio.gather(node.async_refresh(), lxc.async_refresh())
    await hass.async_block_till_done()

    assert not node.last_update_success
    assert not lxc.last_update_success
    assert fake_api.logins.count(LEARNED[1]) == 1
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


async def test_a_coordinator_polling_after_a_failed_walk_sends_no_login(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the next coordinator takes the failed walk's outcome before reading.

    Its read would go through the library's renewal and login first, one
    more failed login on the node for every coordinator that polls.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    coordinators = current_entry.runtime_data[COORDINATORS]
    node = coordinators[f"{ProxmoxType.Node}_{NODE}"]
    lxc = coordinators[f"{ProxmoxType.LXC}_100"]
    fake_api.dead_hosts.add(CONFIGURED)
    fake_api.login_refusing_hosts.update(LEARNED)
    _age_the_ticket(client)
    await node.async_refresh()
    logins = list(fake_api.logins)

    await lxc.async_refresh()
    await hass.async_block_till_done()

    assert not lxc.last_update_success
    assert fake_api.logins == logins
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


async def test_a_node_found_by_a_walk_answers_only_for_itself(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test a refusal after the next move starts a walk of its own.

    The walk found a node; that node went as well, and the client moved to
    one that refuses. The earlier outcome says nothing about that one.
    """
    hosts = ("192.0.2.10", "192.0.2.11", "192.0.2.12", "192.0.2.13")
    fake_api.routes["cluster/status"] = [
        {"type": "node", "name": NODE, "ip": CONFIGURED, "local": 1, "online": 1},
        *(
            {"type": "node", "name": f"node{n}", "ip": ip, "local": 0, "online": 1}
            for n, ip in enumerate(hosts)
        ),
    ]
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == (CONFIGURED, *hosts)
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]
    fake_api.dead_hosts.add(CONFIGURED)
    fake_api.login_refusing_hosts.update(hosts[::2])
    _age_the_ticket(client)
    await node.async_refresh()
    assert client.host == hosts[1]

    fake_api.dead_hosts.add(hosts[1])
    await node.async_refresh()
    await hass.async_block_till_done()

    assert node.last_update_success
    assert client.host == hosts[3]
    assert not hass.config_entries.flow.async_progress()


async def test_a_running_session_refused_by_the_configured_host_asks(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a refusal by the configured host itself is final, other nodes known."""
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]
    fake_api.login_refusing_hosts.add(CONFIGURED)
    _age_the_ticket(client)
    fake_api.logins.clear()

    await node.async_refresh()
    await hass.async_block_till_done()

    assert not node.last_update_success
    assert client.host == CONFIGURED
    assert set(fake_api.logins) == {CONFIGURED}
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


async def test_a_certificate_refused_at_the_login_is_reported(
    hass: HomeAssistant, fake_api: FakeProxmox
) -> None:
    """
    Test a certificate that does not verify sends the login nowhere else.

    That host is there. Moving to the node next to it would hide what is
    wrong with this one for as long as the other keeps answering, and a
    token setup - whose first read goes through `request()` - reports it
    too.
    """
    client = ProxmoxClient(
        hass,
        host=CONFIGURED,
        user="homeassistant",
        password="secret",  # noqa: S106 - invented
        realm="pve",
        verify_ssl=False,
        fallback_hosts=LEARNED,
    )
    logins = 0

    async def login(**_kwargs: Any) -> None:
        nonlocal logins
        logins += 1
        msg = f"SSL error connecting to {CONFIGURED}"
        raise ProxmoxSSLError(msg) from ssl_rejection(CONFIGURED)

    real_init = ProxmoxVE.__init__

    def refuse(self: Any, *args: Any, **kwargs: Any) -> None:
        real_init(self, *args, **kwargs)
        self.auth._get_new_tokens = login  # noqa: SLF001

    with (
        patch.object(ProxmoxVE, "__init__", refuse),
        pytest.raises(ProxmoxSSLError),
    ):
        await client.build_client()

    assert logins == 1
    assert fake_api.hosts_seen == []


async def test_a_node_the_cluster_calls_offline_is_not_asked_after(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the reads for a node that is off are skipped, with a reason.

    Everything goes to one host, which forwards what belongs to another
    node. With that node down, pveproxy waits and then answers 595 "No
    route to host" - once per guest, storage and node read, every poll,
    seconds at a time. Worse, a connection it drops there looks exactly
    like a host that went away, which is what sent the client around the
    cluster on a live four-node test.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.LXC}_100"]

    for row in fake_api.routes["cluster/resources"]:
        if row.get("type") == "node" and row.get("node") == NODE:
            row["status"] = "offline"
    # The shared read is a few seconds old; in the real world the next
    # burst reads again.
    shared_resources(hass, current_entry).forget()
    fake_api.calls.clear()
    await coordinator.async_refresh()

    assert not coordinator.last_update_success
    assert "offline" in str(coordinator.last_exception)
    assert not [path for path in fake_api.paths() if path.startswith(f"nodes/{NODE}/")]


async def test_a_host_that_answers_is_kept(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test a failed read does not move a client whose host is fine.

    The library asks the host `version` before switching. Without that, a
    read that cannot be answered here - a guest on a node that is down -
    read as "this host stopped answering", and every coordinator took the
    client one node further around the cluster.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]

    # What pveproxy does for a node it cannot reach: it drops the
    # connection, on the host that is answering perfectly well.
    fake_api.routes["nodes"] = connection_refused(CONFIGURED)
    await node.async_refresh()

    assert not node.last_update_success
    assert client.host == CONFIGURED
    assert client.hosts == (CONFIGURED, *LEARNED)


async def test_a_start_where_the_other_nodes_want_a_ticket_first(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test a fallback node is used although it refuses the read that proves it.

    `version` needs authentication, and a password client has no ticket
    before it logs in - so every healthy node answers 401 while the
    configured one is down. Taken for silence, that left the reload of a
    live cluster failing with "connection is unreachable" for as long as
    the node stayed off, with three nodes running.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )
    fake_api.dead_hosts.add(CONFIGURED)
    fake_api.routes["version"] = api_error(
        401, "authentication failure", "no ticket was sent"
    )

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.host == LEARNED[0]


async def test_a_node_that_is_off_is_left_alone_from_the_first_refresh(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test setup knows which nodes are off before any coordinator asks.

    Setup reads `cluster/resources` itself, and that read used to tell the
    shared one nothing - so on a start with a node switched off, every
    node-scoped coordinator of that node still waited out pveproxy's
    answer on its first refresh. Seconds apiece, with Home Assistant
    reporting that it is waiting for the integration all the while.
    """
    for row in fake_api.routes["cluster/resources"]:
        if row.get("type") == "node" and row.get("node") == NODE:
            row["status"] = "offline"

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    # The node listing is cluster-wide and answered by the host itself;
    # everything addressed to the node that is off was skipped.
    assert not [path for path in fake_api.paths() if path.startswith(f"nodes/{NODE}/")]


async def test_the_ha_admin_credentials_start_where_the_entry_ended_up(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test a start with the host down keeps the HA buttons and sensors.

    The second set of credentials logs in on its own. Sent to the
    configured host with nowhere else to go, it failed while the entry
    itself had long moved on - and what it is for was missing until the
    next reload.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            CONF_CLUSTER_HOSTS: list(LEARNED),
            CONF_HA_ADMIN_USERNAME: "root",
            CONF_HA_ADMIN_TOKEN_NAME: "ha",
            CONF_HA_ADMIN_PASSWORD: "admin-secret",
            CONF_HA_ADMIN_REALM: "pam",
        },
    )
    fake_api.dead_hosts.add(CONFIGURED)

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    admin: ProxmoxClient | None = current_entry.runtime_data[PROXMOX_HA_ADMIN_CLIENT]
    assert admin is not None
    assert admin.host == LEARNED[0]


async def test_the_ha_admin_credentials_follow_when_the_host_goes(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the HA reads move to another node like everything else does."""
    fake_api.routes["cluster/ha/status/current"] = []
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
    admin: ProxmoxClient = current_entry.runtime_data[PROXMOX_HA_ADMIN_CLIENT]
    assert admin.hosts == (CONFIGURED, *LEARNED)
    status = current_entry.runtime_data[COORDINATORS][
        f"{ProxmoxType.Proxmox}_ha_status"
    ]

    fake_api.dead_hosts.add(CONFIGURED)
    await status.async_refresh()

    assert status.last_update_success
    assert admin.host == LEARNED[0]


FQDN_ENTRY = {CONF_HOST: "pve.example.com", CONF_VERIFY_SSL: True}


@pytest.mark.parametrize(
    ("host", "domain"),
    [
        ("pve.example.com", "example.com"),
        ("PVE.Example.COM", "example.com"),
        ("pve", None),
        ("pve.", None),
        ("192.0.2.10", None),
        ("2001:db8::1", None),
        ("[2001:db8::1]", None),
    ],
)
def test_the_domain_comes_from_a_full_name_only(host: str, domain: str | None) -> None:
    """Test an address or a short name gives no domain to try the nodes under."""
    assert _domain_of(host) == domain


@pytest.mark.parametrize(
    ("data", "learned"),
    [
        (
            FQDN_ENTRY,
            (
                "pve.example.com",
                "pve2.example.com",
                "192.0.2.10",
                "pve3.example.com",
                "192.0.2.11",
            ),
        ),
        (
            {CONF_HOST: "PVE.Example.com", CONF_VERIFY_SSL: True},
            (
                "PVE.Example.com",
                "pve2.example.com",
                "192.0.2.10",
                "pve3.example.com",
                "192.0.2.11",
            ),
        ),
        (
            {CONF_HOST: "pve.example.com", CONF_VERIFY_SSL: False},
            ("pve.example.com", "192.0.2.10", "192.0.2.11"),
        ),
        (
            {CONF_HOST: CONFIGURED, CONF_VERIFY_SSL: True},
            (CONFIGURED, "192.0.2.10", "192.0.2.11"),
        ),
        (
            {CONF_HOST: "pve", CONF_VERIFY_SSL: True},
            ("pve", "192.0.2.10", "192.0.2.11"),
        ),
    ],
)
async def test_other_nodes_are_tried_by_name_where_certificates_are_checked(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    data: dict[str, Any],
    learned: tuple[str, ...],
) -> None:
    """
    Test a node is learned as `<node>.<domain>` before its address (#809).

    Only where the configured host is a full name and the certificate is
    checked: an address or a short name has no domain to borrow, and
    without verification the address is enough. The local node is the
    configured host, so it is learned neither by name nor by address.
    """
    hass.config_entries.async_update_entry(
        current_entry, data={**current_entry.data, **data}
    )

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == learned
    assert current_entry.data[CONF_CLUSTER_HOSTS] == list(learned[1:])


async def test_the_move_reaches_a_node_whose_certificate_names_it(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the reported problem: with verification on, no node was ever moved to.

    The certificates hold the nodes' names only, so every address is
    refused before it answers and the whole cluster looked down while one
    node rebooted.
    """
    hass.config_entries.async_update_entry(
        current_entry, data={**current_entry.data, **FQDN_ENTRY}
    )
    fake_api.ssl_rejecting_hosts.update(("192.0.2.10", "192.0.2.11"))
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]

    fake_api.dead_hosts.add("pve.example.com")
    await node.async_refresh()

    assert node.last_update_success
    assert client.host == "pve2.example.com"
