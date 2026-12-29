# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Tests for starting a backup from Home Assistant, and seeing it run."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aioproxmox.exceptions import ProxmoxAuthError, ProxmoxConnectionError
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.proxmoxve_custom import DOMAIN
from custom_components.proxmoxve_custom.const import (
    CONF_BACKUP_STORAGE,
    CONF_NODES,
    COORDINATORS,
    PROXMOX_CLIENT,
    TRACKED,
)
from custom_components.proxmoxve_custom.coordinator import (
    parse_backup,
    parse_running_backup,
)
from custom_components.proxmoxve_custom.services import (
    SERVICE_BACKUP,
    BackupPlan,
    _async_start,
    async_register_services,
    backup_running_on,
    entry_hosting_guest,
    entry_tracking_node,
    loaded_entries,
    plan_backups,
    resolve_device,
    targeted_devices,
    vzdump_parameters,
)

from .fake_api import NODE, FakeProxmox, api_error
from .test_setup_full import _setup, _state

# What `tasks?source=active&typefilter=vzdump` lists while a run is on.
RUNNING = [
    {
        "type": "vzdump",
        "id": "101",
        "starttime": 1_789_470_000,
        "status": "running",
        "user": "root@pam",
        "upid": "UPID:pve:0022399A:011DCC6B:6AA92530:vzdump:101:root@pam:",
    }
]


def _plan(**kwargs) -> BackupPlan:  # noqa: ANN003
    entry = MockConfigEntry(domain=DOMAIN, options=kwargs.pop("options", {}))
    return BackupPlan(entry, kwargs.pop("node", NODE), **kwargs)


def test_parameters_for_named_guests() -> None:
    """Test the guest ids become the comma list vzdump wants, in order."""
    params = vzdump_parameters(
        {"mode": "snapshot", "storage": "local", "compress": "zstd"},
        _plan(vmids={101, 100}),
    )

    assert params == {
        "vmid": "100,101",
        "mode": "snapshot",
        "storage": "local",
        "compress": "zstd",
    }


def test_parameters_for_everything_on_the_node() -> None:
    """Test everything on the node wins over any ids planned alongside it."""
    params = vzdump_parameters({"mode": "stop"}, _plan(vmids={100}, everything=True))

    assert params == {"all": 1, "mode": "stop"}


def test_the_storage_falls_back_to_the_buttons_option() -> None:
    """Test a call without a storage writes where the backup buttons write."""
    plan = _plan(vmids={100}, options={CONF_BACKUP_STORAGE: "nas"})

    assert vzdump_parameters({}, plan)["storage"] == "nas"
    assert vzdump_parameters({"storage": "elsewhere"}, plan)["storage"] == "elsewhere"
    assert "storage" not in vzdump_parameters({}, _plan(vmids={100}))


def test_notes_need_a_storage() -> None:
    """
    Test a notes template without a storage is refused before the call.

    `pvesh usage /nodes/<node>/vzdump` says `--notes-template` requires
    `storage`; sending it alone gets a parameter error from Proxmox. The
    storage from the options counts.
    """
    with pytest.raises(ServiceValidationError):
        vzdump_parameters({"notes": "{{guestname}}"}, _plan(vmids={100}))

    params = vzdump_parameters(
        {"storage": "backups", "notes": "{{guestname}}"}, _plan(vmids={100})
    )
    assert params["notes-template"] == "{{guestname}}"
    params = vzdump_parameters(
        {"notes": "{{guestname}}"},
        _plan(vmids={100}, options={CONF_BACKUP_STORAGE: "nas"}),
    )
    assert params["notes-template"] == "{{guestname}}"


def test_a_run_in_progress_is_described() -> None:
    """Test the active task list yields the running flag, start and guests."""
    running = parse_running_backup(RUNNING)

    assert running["running"] is True
    assert running["running_guests"] == "101"
    assert running["running_since"].timestamp() == 1_789_470_000
    assert parse_running_backup([]) == {
        "running": False,
        "running_since": None,
        "running_guests": None,
    }
    assert parse_running_backup("nonsense")["running"] is False


def test_the_backup_data_carries_the_run_in_progress() -> None:
    """Test a node with no finished run yet still reports one in progress."""
    data = parse_backup([], NODE, RUNNING)

    assert data.runs == 0
    assert data.running is True
    assert data.running_guests == "101"


async def test_the_legacy_alias_is_not_registered(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
) -> None:
    """The integration registers only the current backup action."""
    await _setup(hass, current_entry)

    assert hass.services.has_service(DOMAIN, SERVICE_BACKUP)
    assert not hass.services.has_service("proxmoxve", SERVICE_BACKUP)


async def test_existing_legacy_service_is_not_overwritten(hass: HomeAssistant) -> None:
    """Leave a service registered by another integration untouched."""
    calls: list[ServiceCall] = []

    @callback
    def handle_backup(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("proxmoxve", SERVICE_BACKUP, handle_backup)
    async_register_services(hass)

    await hass.services.async_call("proxmoxve", SERVICE_BACKUP, blocking=True)
    assert len(calls) == 1


async def test_register_services_does_not_replace_its_own_service(
    hass: HomeAssistant,
) -> None:
    """Test repeated setup leaves the already registered service handler intact."""
    async_register_services(hass)
    handler = hass.services.async_services()[DOMAIN][SERVICE_BACKUP]

    async_register_services(hass)

    assert hass.services.async_services()[DOMAIN][SERVICE_BACKUP] is handler


async def test_targeted_devices_expands_area_floor_and_label_targets(
    hass: HomeAssistant,
) -> None:
    """Test target expansion deduplicates devices from each target kind."""
    device_registry = MagicMock()
    entity_registry = MagicMock()
    area_registry = MagicMock()
    device_registry.async_get.return_value = None
    entity_registry.async_get.side_effect = lambda entity_id: (
        SimpleNamespace(device_id="device_a") if entity_id == "sensor.exists" else None
    )

    def devices_for_area(_registry: object, area_id: str) -> list[SimpleNamespace]:
        return {
            "area_direct": [SimpleNamespace(id="device_a")],
            "area_floor": [SimpleNamespace(id="device_b")],
        }[area_id]

    def entities_for_area(_registry: object, area_id: str) -> list[SimpleNamespace]:
        return {
            "area_direct": [SimpleNamespace(device_id="device_c")],
            "area_floor": [SimpleNamespace(device_id="device_b")],
        }[area_id]

    devices_for_label = [
        SimpleNamespace(id="device_c"),
        SimpleNamespace(id="device_d"),
    ]
    entities_for_label = [
        SimpleNamespace(device_id="device_d"),
        SimpleNamespace(device_id=None),
    ]
    area_registry.async_list_areas.return_value = [
        SimpleNamespace(id="area_floor", floor_id="floor_1"),
        SimpleNamespace(id="other_area", floor_id="floor_2"),
    ]

    with (
        patch(
            "custom_components.proxmoxve_custom.services.dr.async_get",
            return_value=device_registry,
        ),
        patch(
            "custom_components.proxmoxve_custom.services.er.async_get",
            return_value=entity_registry,
        ),
        patch(
            "custom_components.proxmoxve_custom.services.ar.async_get",
            return_value=area_registry,
        ),
        patch(
            "custom_components.proxmoxve_custom.services.dr.async_entries_for_area",
            side_effect=devices_for_area,
        ),
        patch(
            "custom_components.proxmoxve_custom.services.er.async_entries_for_area",
            side_effect=entities_for_area,
        ),
        patch(
            "custom_components.proxmoxve_custom.services.dr.async_entries_for_label",
            return_value=devices_for_label,
        ),
        patch(
            "custom_components.proxmoxve_custom.services.er.async_entries_for_label",
            return_value=entities_for_label,
        ),
    ):
        found = targeted_devices(
            hass,
            {
                "area_id": ["area_direct"],
                "floor_id": "floor_1",
                "device_id": ["device_a", "device_a"],
                "entity_id": ["sensor.exists", "sensor.missing"],
                "label_id": ["label_1"],
            },
        )

    assert found == ["device_a", "device_c", "device_b", "device_d"]


async def test_target_resolution_rejects_unknown_and_unowned_devices(
    hass: HomeAssistant,
) -> None:
    """Test unknown registry ids and devices outside loaded entries are refused."""
    registry = MagicMock()
    registry.async_get.return_value = None
    with (
        patch(
            "custom_components.proxmoxve_custom.services.dr.async_get",
            return_value=registry,
        ),
        pytest.raises(ServiceValidationError, match="backup_target_unknown"),
    ):
        resolve_device(hass, "missing")

    device = SimpleNamespace(
        identifiers={(DOMAIN, "gone_NODE_pve")}, name="Old node", name_by_user=None
    )
    registry.async_get.return_value = device
    with (
        patch(
            "custom_components.proxmoxve_custom.services.dr.async_get",
            return_value=registry,
        ),
        pytest.raises(ServiceValidationError, match="backup_target_not_supported"),
    ):
        resolve_device(hass, "old")


async def test_target_resolution_ignores_foreign_identifiers_and_unknown_guests(
    hass: HomeAssistant,
) -> None:
    """Test foreign and stale identifiers are ignored, and stale guests rejected."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.runtime_data = {TRACKED: {CONF_NODES: [NODE]}, COORDINATORS: {}}
    registry = MagicMock()
    device = SimpleNamespace(
        identifiers={("another_domain", "x_NODE_pve"), (DOMAIN, "gone_NODE_pve")},
        name="Old device",
        name_by_user=None,
    )
    registry.async_get.return_value = device
    with (
        patch(
            "custom_components.proxmoxve_custom.services.dr.async_get",
            return_value=registry,
        ),
        patch(
            "custom_components.proxmoxve_custom.services.loaded_entries",
            return_value=[entry],
        ),
    ):
        with pytest.raises(ServiceValidationError, match="backup_target_not_supported"):
            resolve_device(hass, "stale")

        device.identifiers = {(DOMAIN, f"{entry.entry_id}_QEMU_999")}
        with (
            patch(
                "custom_components.proxmoxve_custom.services.entry_hosting_guest",
                return_value=None,
            ),
            pytest.raises(ServiceValidationError, match="backup_unknown_guest"),
        ):
            resolve_device(hass, "unknown_guest")

        device.identifiers = {(DOMAIN, f"{entry.entry_id}_STORAGE_local")}
        with pytest.raises(ServiceValidationError, match="backup_target_not_supported"):
            resolve_device(hass, "unsupported")

        device.identifiers = set()
        with pytest.raises(ServiceValidationError, match="backup_target_not_supported"):
            resolve_device(hass, "no_identifiers")


async def test_loaded_entry_lookups_ignore_unloaded_entries(
    hass: HomeAssistant, current_entry: MockConfigEntry, fake_api: FakeProxmox
) -> None:
    """Test helper lookups find the loaded node and guest owners."""
    await _setup(hass, current_entry)

    assert current_entry in loaded_entries(hass)
    assert entry_tracking_node(hass, NODE) is current_entry
    assert entry_tracking_node(hass, "elsewhere") is None
    hosting = entry_hosting_guest(hass, 101)
    assert hosting is not None
    assert hosting == (current_entry, NODE)
    assert entry_hosting_guest(hass, 999) is None


async def test_all_without_device_targets_expands_every_tracked_node(
    hass: HomeAssistant, current_entry: MockConfigEntry, fake_api: FakeProxmox
) -> None:
    """Test all by itself creates one all-guest plan per loaded node."""
    await _setup(hass, current_entry)

    (plan,) = plan_backups(hass, {"all": True}, [])

    assert plan.entry is current_entry
    assert plan.node == NODE
    assert plan.everything


async def test_running_state_and_start_without_backup_coordinator(
    hass: HomeAssistant,
) -> None:
    """Test absent coordinator means not running and does not block a start."""
    client = MagicMock()
    runtime_data = {PROXMOX_CLIENT: client, COORDINATORS: {}}
    entry = SimpleNamespace(runtime_data=runtime_data, options={})
    plan = BackupPlan(entry=entry, node=NODE, vmids={101})
    assert not backup_running_on(plan)

    post = AsyncMock(return_value="UPID:sample")
    with patch("custom_components.proxmoxve_custom.services.post_api", post):
        result = await _async_start(hass, plan, {"vmid": "101"})

    assert result == {"node": NODE, "upid": "UPID:sample", "vmid": "101"}
    post.assert_awaited_once_with(
        client.get_api_client.return_value, f"nodes/{NODE}/vzdump", vmid="101"
    )


async def test_unreachable_node_is_reported_as_a_home_assistant_error(
    hass: HomeAssistant,
) -> None:
    """Test connection failures are translated to the unreachable service error."""
    client = MagicMock()
    entry = SimpleNamespace(
        runtime_data={PROXMOX_CLIENT: client, COORDINATORS: {}}, options={}
    )
    plan = BackupPlan(entry=entry, node=NODE, vmids={101})
    post = AsyncMock(side_effect=ProxmoxConnectionError("node offline"))

    with (
        patch("custom_components.proxmoxve_custom.services.post_api", post),
        pytest.raises(HomeAssistantError, match="backup_unreachable"),
    ):
        await _async_start(hass, plan, {"vmid": "101"})


async def test_the_service_starts_a_backup_and_returns_the_task(
    hass: HomeAssistant,
    fake_api: FakeProxmox,
    current_entry: MockConfigEntry,
) -> None:
    """Test the call posts to vzdump with the parameters and hands back the UPID."""
    await _setup(hass, current_entry)

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_BACKUP,
        {"node": NODE, "vmid": [101], "storage": "local", "mode": "snapshot"},
        blocking=True,
        return_response=True,
    )

    posts = [call for call in fake_api.calls if call[0] == "POST"]
    assert posts, "nothing was posted"
    _, path, data, params = posts[-1]
    assert path == f"nodes/{NODE}/vzdump"
    sent = {**(data or {}), **(params or {})}
    assert sent == {"vmid": "101", "mode": "snapshot", "storage": "local"}
    assert response["skipped"] == []
    (run,) = response["runs"]
    assert run["upid"].startswith("UPID:")
    assert run["node"] == NODE


async def test_the_service_refuses_a_node_nobody_tracks(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a node no entry tracks is a validation error, not a silent no-op."""
    await _setup(hass, current_entry)

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, SERVICE_BACKUP, {"node": "elsewhere", "all": True}, blocking=True
        )


async def test_a_refusal_by_proxmox_reaches_the_caller(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a 403 - VM.Backup missing, say - comes back as an error with its text."""
    await _setup(hass, current_entry)
    fake_api.post_error = api_error(
        403, "Permission check failed", "(/vms/101, [VM.Backup])"
    )

    with pytest.raises(HomeAssistantError, match=r"VM\.Backup"):
        await hass.services.async_call(
            DOMAIN, SERVICE_BACKUP, {"node": NODE, "vmid": [101]}, blocking=True
        )


async def test_a_refused_login_reaches_the_caller_as_a_refusal(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a token or password refused on the way is a translated error too."""
    await _setup(hass, current_entry)
    fake_api.post_error = ProxmoxAuthError("Couldn't authenticate: Code 401")

    with pytest.raises(HomeAssistantError, match="refused to start the backup"):
        await hass.services.async_call(
            DOMAIN, SERVICE_BACKUP, {"node": NODE, "vmid": [101]}, blocking=True
        )


async def test_the_node_shows_a_backup_running(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the binary sensor is on while the active task list has a vzdump."""
    fake_api.routes[f"nodes/{NODE}/tasks?typefilter=vzdump&source=active&limit=1"] = (
        RUNNING
    )
    await _setup(hass, current_entry)
    entry_id = current_entry.entry_id

    state = _state(
        hass, current_entry, f"{entry_id}_backup_{NODE}_running", "binary_sensor"
    )
    assert state.state == "on"
    assert state.attributes["running_guests"] == "101"


async def test_the_node_shows_no_backup_running_when_the_list_is_empty(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the sensor exists and is off when nothing runs."""
    fake_api.routes[f"nodes/{NODE}/tasks?typefilter=vzdump&source=active&limit=1"] = []
    await _setup(hass, current_entry)
    entry_id = current_entry.entry_id

    state = _state(
        hass, current_entry, f"{entry_id}_backup_{NODE}_running", "binary_sensor"
    )
    assert state.state == "off"


def _device(hass: HomeAssistant, entry: MockConfigEntry, identifier: str) -> str:
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, f"{entry.entry_id}_{identifier}"), entry.entry_id
    )
    assert device is not None, identifier
    return device.id


def _posts(fake_api: FakeProxmox) -> list[tuple[str, dict]]:
    return [
        (path, {**(data or {}), **(params or {})})
        for method, path, data, params in fake_api.calls
        if method == "POST"
    ]


async def test_naming_nothing_is_a_mistake(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test no target, no guest, no node and no 'all' is refused, not a no-op."""
    await _setup(hass, current_entry)

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, SERVICE_BACKUP, {"mode": "snapshot"}, blocking=True
        )
    assert _posts(fake_api) == []


async def test_a_guest_device_as_target_finds_its_node(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test targeting guest devices is enough - node and storage are looked up.

    The VM's and the container's devices are the target; the node comes
    from their coordinators, the storage from the buttons' option.
    """
    hass.config_entries.async_update_entry(
        current_entry, options={**current_entry.options, CONF_BACKUP_STORAGE: "ext"}
    )
    await _setup(hass, current_entry)

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_BACKUP,
        {
            "device_id": [
                _device(hass, current_entry, "QEMU_101"),
                _device(hass, current_entry, "LXC_100"),
            ]
        },
        blocking=True,
        return_response=True,
    )

    assert _posts(fake_api) == [
        (
            f"nodes/{NODE}/vzdump",
            {"vmid": "100,101", "mode": "snapshot", "storage": "ext"},
        )
    ]
    assert [run["node"] for run in response["runs"]] == [NODE]


async def test_a_node_device_as_target_backs_up_everything_on_it(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a node device means every guest it hosts, like the button."""
    await _setup(hass, current_entry)

    await hass.services.async_call(
        DOMAIN,
        SERVICE_BACKUP,
        {"device_id": _device(hass, current_entry, f"NODE_{NODE}"), "mode": "stop"},
        blocking=True,
    )

    assert _posts(fake_api) == [(f"nodes/{NODE}/vzdump", {"all": 1, "mode": "stop"})]


async def test_the_cluster_device_as_target_runs_on_every_node(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test the cluster device means one run per tracked node."""
    await _setup(hass, current_entry)

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_BACKUP,
        {"device_id": _device(hass, current_entry, "cluster")},
        blocking=True,
        return_response=True,
    )

    assert [path for path, _ in _posts(fake_api)] == [f"nodes/{NODE}/vzdump"]
    assert response["runs"][0]["all"] == 1


async def test_an_entity_as_target_counts_for_its_device(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a guest's entity picks the guest, as targets do everywhere."""
    await _setup(hass, current_entry)
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{current_entry.entry_id}_101_status"
    )
    assert entity_id is not None

    await hass.services.async_call(
        DOMAIN, SERVICE_BACKUP, {"entity_id": entity_id}, blocking=True
    )

    assert _posts(fake_api) == [
        (f"nodes/{NODE}/vzdump", {"vmid": "101", "mode": "snapshot"})
    ]


async def test_guest_ids_alone_are_looked_up_to_their_node(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test `vmid` without a node works; an unknown id is refused."""
    await _setup(hass, current_entry)

    await hass.services.async_call(
        DOMAIN, SERVICE_BACKUP, {"vmid": [100, 101]}, blocking=True
    )
    assert _posts(fake_api) == [
        (f"nodes/{NODE}/vzdump", {"vmid": "100,101", "mode": "snapshot"})
    ]

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, SERVICE_BACKUP, {"vmid": [999]}, blocking=True
        )


async def test_a_storage_device_cannot_be_backed_up(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """Test a storage device as target is refused with a message, not posted."""
    await _setup(hass, current_entry)

    with pytest.raises(ServiceValidationError, match="cannot be backed up"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_BACKUP,
            {"device_id": _device(hass, current_entry, "STORAGE_pve/local")},
            blocking=True,
        )
    assert _posts(fake_api) == []


async def test_a_node_with_a_run_in_progress_is_skipped_on_request(
    hass: HomeAssistant, fake_api: FakeProxmox, current_entry: MockConfigEntry
) -> None:
    """
    Test `skip_if_running` leaves a busy node out and says so.

    vzdump holds one lock per node, so a second run would queue behind the
    first for as long as it takes. Without the flag the call goes through
    and Proxmox queues it, as it always did.
    """
    fake_api.routes[f"nodes/{NODE}/tasks?typefilter=vzdump&source=active&limit=1"] = (
        RUNNING
    )
    await _setup(hass, current_entry)

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_BACKUP,
        {"node": NODE, "all": True, "skip_if_running": True},
        blocking=True,
        return_response=True,
    )
    assert response == {"runs": [], "skipped": [NODE]}
    assert _posts(fake_api) == []

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_BACKUP,
        {"node": NODE, "all": True},
        blocking=True,
        return_response=True,
    )
    assert response["skipped"] == []
    assert len(_posts(fake_api)) == 1
