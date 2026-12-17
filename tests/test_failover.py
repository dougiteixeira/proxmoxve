# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for moving to another node of the cluster when the configured one is gone."""

import socket
import threading
import time
from contextlib import AbstractContextManager
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_VERIFY_SSL
from homeassistant.core import HomeAssistant
from proxmoxer import AuthenticationError
from proxmoxer.core import ResourceException
from pytest_homeassistant.common import MockConfigEntry
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import (
    ConnectTimeout,
    ReadTimeout,
    RequestException,
    SSLError,
)

from custom_components.proxmoxve_custom import _domain_of, api
from custom_components.proxmoxve_custom.api import ProxmoxClient
from custom_components.proxmoxve_custom.const import (
    CONF_CLUSTER_HOSTS,
    CONF_TOKEN_NAME,
    COORDINATORS,
    PROXMOX_CLIENT,
    ProxmoxType,
)
from custom_components.proxmoxve_custom.coordinator import shared_resources

from .fake_api import NODE, Answers, FakeProxmox

CONFIGURED = "192.168.10.101"
LEARNED = ("192.0.2.10", "192.0.2.11")
NAME = "pve.example.com"


def _dead_host(client: ProxmoxClient) -> None:
    """
    Make the host the client is on stop answering `version`.

    The failover asks before it switches, so a test about switching has to
    say that the current host is really gone.
    """
    api = MagicMock(name="the host that went away")
    api.version.get.side_effect = RequestsConnectionError("refused")
    client._proxmox = api  # noqa: SLF001


def _client() -> ProxmoxClient:
    """
    Return a token client for the configured host, built without network.

    A token client asks `version` when it is built; here it is answered.
    """
    client = ProxmoxClient(
        host=CONFIGURED,
        user="homeassistant",
        password="secret",  # noqa: S106 - invented
        token_name="homeassistant",  # noqa: S106 - not a secret
        realm="pve",
        verify_ssl=False,
    )
    with patch("proxmoxer.ProxmoxResource.get", return_value={"version": "9.1"}):
        client.build_client()
    return client


def test_learned_hosts_come_after_the_configured_one() -> None:
    """Test the configured host stays first and repeats are dropped."""
    client = _client()

    client.learn_hosts([*LEARNED, CONFIGURED, LEARNED[0], "", None])

    assert client.hosts == (CONFIGURED, *LEARNED)
    assert client.host == CONFIGURED


def test_replacing_hosts_removes_retired_peers() -> None:
    """Test refreshed membership drops cached peers and deduplicates addresses."""
    client = _client()
    client.learn_hosts(LEARNED)

    client.learn_hosts([LEARNED[1], CONFIGURED, LEARNED[1], "", None], replace=True)

    assert client.hosts == (CONFIGURED, LEARNED[1])
    assert client.host == CONFIGURED


@pytest.mark.parametrize("members", [[LEARNED[1]], ["192.0.2.12"]])
def test_replacing_hosts_preserves_the_connected_endpoint(members: list[str]) -> None:
    """Test reindexing or an unadvertised address does not retarget the API."""
    client = _client()
    client.learn_hosts(LEARNED)
    _dead_host(client)
    with patch.object(client, "_build", return_value=MagicMock()):
        assert client.failover(client.generation)
        _dead_host(client)
        assert client.failover(client.generation)
    assert client.host == LEARNED[1]
    api = client.get_api_client()
    generation = client.generation

    client.learn_hosts(members, replace=True)

    assert client.host == LEARNED[1]
    assert LEARNED[0] not in client.hosts
    assert client.get_api_client() is api
    assert client.generation == generation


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


def test_failover_moves_to_the_first_host_that_answers() -> None:
    """Test a host that refuses is skipped and the next one taken."""
    client = _client()
    client.learn_hosts(LEARNED)
    _dead_host(client)
    before = client.get_api_client()

    def build(host: str) -> MagicMock:
        api = MagicMock(name=host)
        if host == LEARNED[0]:
            api.version.get.side_effect = RequestsConnectionError("refused")
        return api

    with patch.object(client, "_build", side_effect=build):
        assert client.failover(client.generation) is True

    assert client.host == LEARNED[1]
    assert client.get_api_client() is not before
    assert client.generation == 1


def test_failover_with_nothing_else_answering_reports_that() -> None:
    """Test the original failure stands when no other node answers."""
    client = _client()
    client.learn_hosts(LEARNED)
    _dead_host(client)

    def build(host: str) -> MagicMock:
        api = MagicMock(name=host)
        api.version.get.side_effect = AuthenticationError("code: 595")
        return api

    with patch.object(client, "_build", side_effect=build):
        assert client.failover(client.generation) is False

    assert client.host == CONFIGURED
    assert client.generation == 0


def test_a_fallback_that_is_passed_over_leaves_nothing_behind() -> None:
    """Test every poll of a long outage does not keep another open session."""
    client = _client()
    client.learn_hosts(LEARNED)
    _dead_host(client)
    issued = list(client._issued)  # noqa: SLF001

    with (
        patch(
            "proxmoxer.ProxmoxResource.get",
            side_effect=ResourceException(503, "Error", "not now"),
        ),
        patch("requests.Session.close", autospec=True) as close,
    ):
        assert client.failover(client.generation) is False

    assert client._issued == issued  # noqa: SLF001
    assert close.call_count == len(LEARNED)


def test_a_single_host_has_nowhere_to_go() -> None:
    """Test a client that learned nothing does not pretend to fail over."""
    client = _client()

    assert client.failover(client.generation) is False


def test_a_poll_that_saw_the_old_generation_does_not_switch_again() -> None:
    """
    Test the second of two concurrent failures does not move a second time.

    Every coordinator polls on its own, so several hit the dead host at once.
    The first one through switches; the others show the generation they saw
    before their request and are simply told a working host is in place.
    """
    client = _client()
    client.learn_hosts(LEARNED)
    _dead_host(client)
    seen = client.generation

    with patch.object(client, "_build", side_effect=lambda host: MagicMock(name=host)):
        assert client.failover(seen) is True
        assert client.host == LEARNED[0]
        assert client.failover(seen) is True

    assert client.host == LEARNED[0]
    assert client.generation == 1


async def test_the_cluster_stays_in_home_assistant_when_the_host_goes(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the reported problem: one host down took the whole cluster out.

    Everything goes through the configured host's pveproxy. Once it is
    gone, the client moves to a node it learned from `cluster/status` and
    the coordinators keep reading - through the object the client is using
    now, not the one they were built with.
    """
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.hosts == (CONFIGURED, "192.0.2.10", "192.0.2.11")
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]
    built_with = node._proxmox  # noqa: SLF001

    fake_api.dead_hosts.add(CONFIGURED)
    await node.async_refresh()

    assert node.last_update_success
    assert client.host == "192.0.2.10"
    assert node.proxmox is client.get_api_client()
    assert node.proxmox is not built_with
    # The dead host was tried once for this poll, then the fallback answered.
    assert fake_api.hosts_seen[-1] == "192.0.2.10"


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


async def test_the_entry_remembers_the_cluster_for_the_next_start(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the addresses read from `cluster/status` are kept in the entry."""
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.data[CONF_CLUSTER_HOSTS] == list(LEARNED)


@pytest.mark.parametrize("token_name", ["", "homeassistant"], ids=["password", "token"])
async def test_a_start_while_the_configured_host_is_down(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    token_name: str,
) -> None:
    """
    Test the reported problem: a restart took the entry out until the node was back.

    The fallback was learned from `cluster/status` once a connection stood,
    and was forgotten with the session. Home Assistant restarting while the
    configured node is down - a rack rebuild, in the report - then had
    nowhere to go, because setup begins against the configured host and
    nothing else was known.

    A password is checked while the client is built, a token only by the
    read after it. The host can be found gone in either place.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            CONF_TOKEN_NAME: token_name,
            CONF_CLUSTER_HOSTS: list(LEARNED),
        },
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


async def test_a_refused_password_is_not_tried_on_the_other_nodes(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a host that answers the login with a 401 is not a host that is gone."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )

    with patch(
        "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
        side_effect=AuthenticationError("code: 401"),
    ) as login:
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_ERROR
    assert login.call_count == 1
    # The form for new credentials is open, and it is for this entry.
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]
    assert flows[0]["context"]["entry_id"] == current_entry.entry_id


@pytest.mark.parametrize("token_name", ["", "homeassistant"], ids=["password", "token"])
@pytest.mark.parametrize("status", [401, 503])
async def test_a_start_passes_over_a_node_that_answers_with_an_error(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    token_name: str,
    status: int,
) -> None:
    """Test the node after it is tried, not only after one that is silent."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            CONF_TOKEN_NAME: token_name,
            CONF_CLUSTER_HOSTS: list(LEARNED),
        },
    )
    fake_api.dead_hosts.add(CONFIGURED)
    fake_api.routes["version"] = Answers(
        ResourceException(status, "Error", "not now"), {"version": "9.1"}
    )

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.host == LEARNED[1]


async def test_a_login_refused_by_a_fallback_asks_for_nothing(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the entry keeps retrying when only another node refuses the password.

    A `pam` password is set per node, so this says nothing about the host
    that is down - and the form for new credentials could not reach it.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={**current_entry.data, CONF_CLUSTER_HOSTS: list(LEARNED)},
    )

    with patch(
        "proxmoxer.backends.https.ProxmoxHTTPAuth._get_new_tokens",
        side_effect=[
            RequestsConnectionError("down"),
            AuthenticationError("code: 401"),
            AuthenticationError("code: 401"),
        ],
    ) as login:
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    assert login.call_count == 3
    assert current_entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.config_entries.flow.async_progress()


async def test_a_start_with_nothing_remembered_waits_as_before(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a host that is down and no known cluster still leaves setup retrying."""
    fake_api.dead_hosts.add(CONFIGURED)

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_RETRY


def test_a_single_host_is_not_read_twice() -> None:
    """
    Test nothing extra is asked of a setup that has nowhere to fall back to.

    The `version` read that proves a host is there is worth one request
    where it can save the entry; where the cluster is one node, or was
    never readable, it would only be a second call for the same answer -
    for a password, whose login has already proved the host. A token is
    built without a request and always asks (#762).
    """
    client = ProxmoxClient(
        host=CONFIGURED,
        user="homeassistant",
        password="secret",  # noqa: S106 - invented
        realm="pve",
        verify_ssl=False,
    )
    with patch.object(client, "_build", side_effect=lambda host: MagicMock(name=host)):
        client.build_client()
        assert client.get_api_client().version.get.call_count == 0

        client.learn_hosts(LEARNED)
        client.build_client()
        assert client.get_api_client().version.get.call_count == 1


def test_a_host_that_answers_is_kept() -> None:
    """
    Test a failed read is no proof that the host is gone.

    A path names a node, and the host forwards what is not its own - so a
    guest or a storage on a node that is down fails on a host that is
    perfectly well. Switching on that walked the cluster, repeating the
    same doomed read on every node; on a cluster of two it lands on the
    node that is actually down. Found on a live four-node cluster.
    """
    client = _client()
    client.learn_hosts(LEARNED)
    alive = MagicMock(name="the host that is fine")
    client._proxmox = alive  # noqa: SLF001

    with patch.object(client, "_build", side_effect=AssertionError("switched")):
        assert client.failover(client.generation) is False

    assert client.host == CONFIGURED
    assert client.generation == 0
    assert client.get_api_client() is alive


def test_the_setup_read_is_proof_enough() -> None:
    """Test the host is not asked twice when setup just found it unreachable."""
    client = _client()
    client.learn_hosts(LEARNED)
    api = MagicMock(name="never asked")
    client._proxmox = api  # noqa: SLF001

    with patch.object(client, "_build", side_effect=lambda host: MagicMock(name=host)):
        assert client.failover(client.generation, verify_current=False) is True

    assert client.host == LEARNED[0]
    assert api.version.get.call_count == 0


async def test_a_node_the_cluster_calls_offline_is_not_asked_after(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test the reads for a node that is off are skipped, with a reason.

    Everything goes to one host, which forwards what belongs to another
    node. With that node down, pveproxy waits and then answers 595 "No
    route to host" - once per guest, storage and node read, every poll,
    seconds at a time, and it was those failures that used to send the
    client looking for another host.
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


def test_a_host_that_refuses_the_read_is_still_a_host() -> None:
    """
    Test a 401 from the host counts as "I am here", not as silence.

    A ticket outlives a host that is away for more than two hours, and the
    renewal is then refused like a wrong password. Asked whether it is
    there, such a host answers 401 - which is an answer, and no reason to
    go looking for another node. On the library line, where `version` is
    read without a ticket at setup, taking this for silence left a reload
    failing in a loop while three nodes were running.
    """
    client = _client()
    client.learn_hosts(LEARNED)
    refusing = MagicMock(name="the host that wants a ticket")
    refusing.version.get.side_effect = ResourceException(
        401, "authentication failure", "no ticket"
    )
    client._proxmox = refusing  # noqa: SLF001

    with patch.object(client, "_build", side_effect=AssertionError("switched")):
        assert client.failover(client.generation) is False

    assert client.host == CONFIGURED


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


def _resolver(names: dict[str, list[str]]) -> AbstractContextManager:
    """Return a getaddrinfo that knows `names`, and every address as itself."""

    def getaddrinfo(host: str, port: int | None, *_: object, **__: object) -> list:
        if host in names:
            addresses = names[host]
        elif host.replace(".", "").isdigit():
            addresses = [host]
        else:
            raise socket.gaierror(socket.EAI_NONAME, "name not known")
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
            for address in addresses
        ]

    return patch(
        "custom_components.proxmoxve_custom.api.socket.getaddrinfo",
        side_effect=getaddrinfo,
    )


@pytest.mark.parametrize(
    ("failure", "names", "fallbacks", "asked"),
    [
        # A standalone server: its own address is all there is to learn.
        (ConnectTimeout, {NAME: [LEARNED[0]]}, LEARNED[:1], [NAME]),
        # A cluster: the other node is still tried, without the wait before it.
        (ConnectTimeout, {NAME: [LEARNED[0]]}, LEARNED, [NAME, LEARNED[1]]),
        # Connecting timed out on every address of the name.
        (ConnectTimeout, {NAME: list(LEARNED)}, LEARNED, [NAME]),
        # The name is all that is broken; the address may well answer.
        (RequestsConnectionError, {}, LEARNED[:1], [NAME, LEARNED[0]]),
        # The name leads to another interface, or to a proxy in front.
        (ConnectTimeout, {NAME: [CONFIGURED]}, LEARNED[:1], [NAME, LEARNED[0]]),
        # The certificate may be good for the address and not for the name.
        (SSLError, {NAME: [LEARNED[0]]}, LEARNED[:1], [NAME, LEARNED[0]]),
    ],
    ids=[
        "standalone",
        "cluster",
        "every-address",
        "name-not-resolved",
        "other-address",
        "certificate",
    ],
)
async def test_a_start_does_not_wait_for_the_same_address_twice(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
    *,
    failure: type[RequestException],
    names: dict[str, list[str]],
    fallbacks: tuple[str, ...],
    asked: list[str],
) -> None:
    """
    Test an address the configured name leads to is not tried a second time.

    `cluster/status` lists the configured host too, by its address. Where
    the entry has its name, that address looked like another node, so a
    start while the server was off waited out the connect timeout twice for
    one and the same machine. Any other failure proves less than that, and
    the address is tried as before.
    """
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            CONF_HOST: NAME,
            CONF_TOKEN_NAME: "homeassistant",
            CONF_CLUSTER_HOSTS: list(fallbacks),
        },
    )
    fake_api.dead_hosts.update({NAME, *LEARNED})
    fake_api.dead_error = failure

    with _resolver(names):
        await hass.config_entries.async_setup(current_entry.entry_id)
        await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.SETUP_RETRY
    assert fake_api.hosts_seen == asked
    # Only passed over for now, not forgotten.
    assert current_entry.data[CONF_CLUSTER_HOSTS] == list(fallbacks)


def _built_by_name(
    names: dict[str, list[str]], failure: Exception, *, moves_to: str | None = None
) -> list[str]:
    """
    Build a client for `NAME`, which fails, and return the hosts it asked.

    With `moves_to` the name leads to that address by the time it fails.
    """
    client = ProxmoxClient(
        host=NAME,
        user="homeassistant",
        password="secret",  # noqa: S106 - invented
        token_name="homeassistant",  # noqa: S106 - not a secret
        realm="pve",
        verify_ssl=False,
        fallback_hosts=LEARNED,
    )
    asked: list[str] = []

    def build(host: str) -> MagicMock:
        def version() -> dict[str, str]:
            asked.append(host)
            if host != NAME:
                return {"version": "9.1"}
            if moves_to is not None:
                names[NAME] = [moves_to]
            raise failure

        api = MagicMock(name=host)
        api.version.get.side_effect = version
        return api

    with _resolver(names), patch.object(client, "_build", side_effect=build):
        client.build_client()

    assert client.host == asked[-1]
    return asked


def test_a_lookup_that_hangs_does_not_hold_up_the_fallback() -> None:
    """Test a DNS server that is down costs a moment, and leaves every host in."""
    client = _client()
    client.learn_hosts(LEARNED)
    client._proxmox = MagicMock()  # noqa: SLF001
    client._proxmox.version.get.side_effect = ConnectTimeout("silent")  # noqa: SLF001
    release = threading.Event()

    def getaddrinfo(*_: object, **__: object) -> list:
        release.wait(10)
        return []

    try:
        with (
            patch(
                "custom_components.proxmoxve_custom.api.socket.getaddrinfo",
                side_effect=getaddrinfo,
            ),
            patch("custom_components.proxmoxve_custom.api.RESOLVE_TIMEOUT", 0.05),
            patch.object(client, "_build", return_value=MagicMock()),
        ):
            started = time.monotonic()
            assert client.failover(client.generation) is True
            assert time.monotonic() - started < 5
    finally:
        release.set()

    assert client.host == LEARNED[0]


def test_lookups_that_hang_do_not_pile_up() -> None:
    """Test a hanging lookup is the only one, also for another client."""
    release = threading.Event()
    started: list[str] = []

    def getaddrinfo(host: str, *_: object, **__: object) -> list:
        started.append(host)
        release.wait(10)
        return []

    try:
        with (
            patch(
                "custom_components.proxmoxve_custom.api.socket.getaddrinfo",
                side_effect=getaddrinfo,
            ),
            patch("custom_components.proxmoxve_custom.api.RESOLVE_TIMEOUT", 0.05),
        ):
            for client in (_client(), _client()):
                for _ in range(3):
                    assert client._addresses(NAME) == set()  # noqa: SLF001
            assert started == [NAME]
    finally:
        release.set()

    # The slot is free again once the lookup came back.
    assert api._LOOKUP_SLOT.acquire(timeout=5)  # noqa: SLF001
    api._LOOKUP_SLOT.release()  # noqa: SLF001


def test_a_lookup_without_a_thread_frees_the_slot() -> None:
    """Test a thread that cannot start leaves the next lookup its turn."""
    with patch.object(threading.Thread, "start", side_effect=RuntimeError("no thread")):
        assert _client()._addresses(NAME) == set()  # noqa: SLF001

    assert api._LOOKUP_SLOT.acquire(blocking=False)  # noqa: SLF001
    api._LOOKUP_SLOT.release()  # noqa: SLF001


def test_a_silent_address_says_nothing_about_the_others() -> None:
    """
    Test a read timeout does not rule out the addresses of a name.

    One address took the connection and went silent. The others were never
    asked, and nothing says which one it was.
    """
    names = {NAME: list(LEARNED)}

    assert _built_by_name(names, ReadTimeout("silent")) == [NAME, LEARNED[0]]


def test_a_name_that_moved_while_it_was_tried_is_no_reason_to_skip() -> None:
    """
    Test the addresses compared are those from before the request.

    The name led to an address that timed out, and by then leads to another
    one. That other address has not been tried, and may well answer.
    """
    names = {NAME: [CONFIGURED]}

    assert _built_by_name(names, ConnectTimeout("timed out"), moves_to=LEARNED[0]) == [
        NAME,
        LEARNED[0],
    ]


def test_the_name_of_the_address_that_stopped_is_passed_over() -> None:
    """Test it holds the other way round, from a node's address to the name."""
    client = _client()
    client.learn_hosts([NAME, LEARNED[0]])
    _dead_host(client)
    client.get_api_client().version.get.side_effect = ConnectTimeout("timed out")

    with (
        _resolver({NAME: [CONFIGURED]}),
        patch.object(
            client, "_build", side_effect=lambda host: MagicMock(name=host)
        ) as build,
    ):
        assert client.failover(client.generation) is True

    assert client.host == LEARNED[0]
    assert [call.args[0] for call in build.call_args_list] == [LEARNED[0]]


FQDN_ENTRY = {CONF_HOST: NAME, CONF_VERIFY_SSL: True}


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
            (NAME, "192.0.2.10", "pve2.example.com", "192.0.2.11"),
        ),
        (
            {CONF_HOST: "PVE.Example.com", CONF_VERIFY_SSL: True},
            ("PVE.Example.com", "192.0.2.10", "pve2.example.com", "192.0.2.11"),
        ),
        (
            {CONF_HOST: NAME, CONF_VERIFY_SSL: False},
            (NAME, "192.0.2.10", "192.0.2.11"),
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
    configured host, so it gets no name of its own.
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
    fake_api.ssl_rejecting_hosts.update(LEARNED)
    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    node = current_entry.runtime_data[COORDINATORS][f"{ProxmoxType.Node}_{NODE}"]

    fake_api.dead_hosts.add(NAME)
    await node.async_refresh()

    assert node.last_update_success
    assert client.host == "pve2.example.com"


async def test_a_start_reaches_a_node_whose_certificate_names_it(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a restart while the configured node is down finds the others by name."""
    hass.config_entries.async_update_entry(
        current_entry,
        data={
            **current_entry.data,
            **FQDN_ENTRY,
            CONF_CLUSTER_HOSTS: ["192.0.2.10", "pve2.example.com", "192.0.2.11"],
        },
    )
    fake_api.ssl_rejecting_hosts.update(LEARNED)
    fake_api.dead_hosts.add(NAME)

    await hass.config_entries.async_setup(current_entry.entry_id)
    await hass.async_block_till_done()

    assert current_entry.state is ConfigEntryState.LOADED
    client: ProxmoxClient = current_entry.runtime_data[PROXMOX_CLIENT]
    assert client.host == "pve2.example.com"
