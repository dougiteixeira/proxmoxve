# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Binary sensor to read Proxmox VE data."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity

from . import COORDINATORS, device_info
from .const import (
    CONF_LXC,
    CONF_NODES,
    CONF_QEMU,
    CONF_STORAGE,
    RESOURCE_CALLBACKS,
    UNDEFINED,
    ProxmoxKeyAPIParse,
    ProxmoxType,
)
from .discovery import selected
from .entity import ProxmoxEntity, ProxmoxEntityDescription

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddEntitiesCallback
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

    from .coordinator import ProxmoxHAResourcesCoordinator


@dataclass(frozen=True, kw_only=True)
class ProxmoxBinarySensorEntityDescription(
    ProxmoxEntityDescription, BinarySensorEntityDescription
):
    """Class describing Proxmox binarysensor entities."""

    on_value: list | None = None
    inverted: bool | None = False
    extra_attrs: list[str] | None = None
    api_category: ProxmoxType | None = (
        None  # Set when the sensor applies to only QEMU or LXC, if None applies to both.
    )


PROXMOX_BINARYSENSOR_NODES: Final[tuple[ProxmoxBinarySensorEntityDescription, ...]] = (
    ProxmoxBinarySensorEntityDescription(
        key=ProxmoxKeyAPIParse.STATUS,
        name="Status",
        device_class=BinarySensorDeviceClass.RUNNING,
        on_value=["online"],
        translation_key="status",
    ),
)

PROXMOX_BINARYSENSOR_UPDATES: Final[
    tuple[ProxmoxBinarySensorEntityDescription, ...]
] = (
    ProxmoxBinarySensorEntityDescription(
        key=ProxmoxKeyAPIParse.UPDATE_AVAIL,
        name="Updates packages",
        device_class=BinarySensorDeviceClass.UPDATE,
        on_value=[True],
        translation_key="update_avail",
    ),
)

PROXMOX_BINARYSENSOR_DISKS: Final[tuple[ProxmoxBinarySensorEntityDescription, ...]] = (
    ProxmoxBinarySensorEntityDescription(
        key=ProxmoxKeyAPIParse.HEALTH,
        name="Health",
        device_class=BinarySensorDeviceClass.PROBLEM,
        on_value=["PASSED", "OK"],
        inverted=True,
        translation_key="health",
    ),
)

PROXMOX_BINARYSENSOR_VM: Final[tuple[ProxmoxBinarySensorEntityDescription, ...]] = (
    ProxmoxBinarySensorEntityDescription(
        key=ProxmoxKeyAPIParse.STATUS,
        name="Status",
        device_class=BinarySensorDeviceClass.RUNNING,
        on_value=["running"],
        translation_key="status",
    ),
    ProxmoxBinarySensorEntityDescription(
        key=ProxmoxKeyAPIParse.HEALTH,
        name="Health",
        device_class=BinarySensorDeviceClass.PROBLEM,
        on_value=["running"],
        inverted=True,
        api_category=ProxmoxType.QEMU,
        translation_key="health",
    ),
    ProxmoxBinarySensorEntityDescription(
        key=ProxmoxKeyAPIParse.LOCKED,
        name="Locked",
        on_value=[True],
        translation_key="locked",
    ),
    # Only for VMs with the agent configured; whether it answers.
    ProxmoxBinarySensorEntityDescription(
        key="agent_running",
        name="Guest agent",
        device_class=BinarySensorDeviceClass.RUNNING,
        on_value=[True],
        api_category=ProxmoxType.QEMU,
        entity_category=EntityCategory.DIAGNOSTIC,
        translation_key="guest_agent",
    ),
)

# Same three flags, same category and defaults as the Home Assistant core
# integration: all diagnostic, all on.
PROXMOX_BINARYSENSOR_STORAGE: Final[
    tuple[ProxmoxBinarySensorEntityDescription, ...]
] = (
    # Whether the node can currently reach the storage - an NFS server
    # going away, a USB disk unplugged.
    ProxmoxBinarySensorEntityDescription(
        key="active",
        name="Storage active",
        icon="mdi:database-check-outline",
        on_value=[True],
        entity_category=EntityCategory.DIAGNOSTIC,
        translation_key="storage_active",
    ),
    ProxmoxBinarySensorEntityDescription(
        key="enabled",
        name="Storage enabled",
        icon="mdi:database-cog-outline",
        on_value=[True],
        entity_category=EntityCategory.DIAGNOSTIC,
        translation_key="storage_enabled",
    ),
    ProxmoxBinarySensorEntityDescription(
        key="shared",
        name="Storage shared",
        icon="mdi:database-sync-outline",
        on_value=[True],
        entity_category=EntityCategory.DIAGNOSTIC,
        translation_key="storage_shared",
    ),
)

PROXMOX_BINARYSENSOR_HA_MANAGED: Final[ProxmoxBinarySensorEntityDescription] = (
    ProxmoxBinarySensorEntityDescription(
        key="ha_managed",
        name="HA managed",
        translation_key="ha_managed",
    )
)


PROXMOX_BINARYSENSOR_HA_STATUS: Final[
    tuple[ProxmoxBinarySensorEntityDescription, ...]
] = (
    ProxmoxBinarySensorEntityDescription(
        key="quorate",
        name="Quorate",
        icon="mdi:check-network-outline",
        on_value=[True],
        translation_key="cluster_quorate",
    ),
    # Carries the CRM master's liveness instead of a "last seen" timestamp:
    # the CRM refreshes that timestamp every few seconds, so a timestamp
    # sensor writes a new state on every poll, while this one only changes
    # when the master actually goes missing.
    ProxmoxBinarySensorEntityDescription(
        key="crm_master_stale",
        name="CRM master stale",
        icon="mdi:crown-outline",
        device_class=BinarySensorDeviceClass.PROBLEM,
        on_value=[True],
        translation_key="ha_crm_master_stale",
    ),
)


PROXMOX_BINARYSENSOR_BACKUP: Final[tuple[ProxmoxBinarySensorEntityDescription, ...]] = (
    # On when the most recent run did not end with "OK" - the task log's
    # verdict, which also covers "job errors", where some guests were
    # backed up and some were not. Diagnostic and off by default, as in
    # the Home Assistant core integration.
    ProxmoxBinarySensorEntityDescription(
        key="status",
        name="Backup status",
        icon="mdi:backup-restore",
        device_class=BinarySensorDeviceClass.PROBLEM,
        on_value=["OK"],
        inverted=True,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        extra_attrs=["status", "guests", "user"],
        translation_key="backup_status",
    ),
    # On while a vzdump run is in progress on the node, with its start and
    # the guests it covers as attributes. On by default: this is what an
    # automation waits for before shutting a node down.
    ProxmoxBinarySensorEntityDescription(
        key="running",
        name="Backup running",
        icon="mdi:backup-restore",
        device_class=BinarySensorDeviceClass.RUNNING,
        on_value=[True],
        extra_attrs=["running_since", "running_guests"],
        translation_key="backup_running",
    ),
)

PROXMOX_BINARYSENSOR_REPLICATION: Final[
    tuple[ProxmoxBinarySensorEntityDescription, ...]
] = (
    ProxmoxBinarySensorEntityDescription(
        key="failing",
        name="Replication failing",
        icon="mdi:folder-alert-outline",
        device_class=BinarySensorDeviceClass.PROBLEM,
        on_value=[True],
        entity_registry_enabled_default=False,
        extra_attrs=["failing_jobs", "jobs"],
        translation_key="replication_failing",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensors."""
    async_add_entities(await async_setup_binary_sensors_nodes(hass, config_entry))
    async_add_entities(await async_setup_binary_sensors_qemu(hass, config_entry))
    async_add_entities(await async_setup_binary_sensors_lxc(hass, config_entry))
    async_add_entities(await async_setup_binary_sensors_storages(hass, config_entry))
    async_add_entities(await async_setup_binary_sensors_ha_status(hass, config_entry))
    async_add_entities(await async_setup_binary_sensors_replication(hass, config_entry))
    async_add_entities(await async_setup_binary_sensors_backup(hass, config_entry))

    async def _async_add_resource(api_category: ProxmoxType, resource_id: str) -> None:
        """Build the binary sensors of a resource discovery found at runtime."""
        only = [resource_id]
        entities: list = []
        if api_category is ProxmoxType.Node:
            for builder in (
                async_setup_binary_sensors_nodes,
                async_setup_binary_sensors_replication,
                async_setup_binary_sensors_backup,
            ):
                entities.extend(await builder(hass, config_entry, only))
        elif api_category is ProxmoxType.QEMU:
            entities = await async_setup_binary_sensors_qemu(hass, config_entry, only)
        elif api_category is ProxmoxType.LXC:
            entities = await async_setup_binary_sensors_lxc(hass, config_entry, only)
        elif api_category is ProxmoxType.Storage:
            entities = await async_setup_binary_sensors_storages(
                hass, config_entry, only
            )
        async_add_entities(entities)

    config_entry.runtime_data[RESOURCE_CALLBACKS].append(_async_add_resource)


async def async_setup_binary_sensors_storages(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    only: list[str] | None = None,
) -> list:
    """Set up the per-storage binary sensors."""
    coordinators = config_entry.runtime_data[COORDINATORS]
    sensors = []

    for storage_id in selected(config_entry, CONF_STORAGE, only):
        coordinator = coordinators.get(f"{ProxmoxType.Storage}_{storage_id}")
        if coordinator is None or coordinator.data is None:
            continue

        sensors.extend(
            create_binary_sensor(
                coordinator=coordinator,
                info_device=device_info(
                    hass=hass,
                    config_entry=config_entry,
                    api_category=ProxmoxType.Storage,
                    resource_id=storage_id,
                    cordinator_resource=coordinator.data,
                ),
                description=description,
                resource_id=storage_id,
                config_entry=config_entry,
            )
            for description in PROXMOX_BINARYSENSOR_STORAGE
            # The flags come from the node's own storage list; when that
            # could not be read there is nothing honest to report.
            if getattr(coordinator.data, description.key, UNDEFINED) is not UNDEFINED
        )

    return sensors


async def async_setup_binary_sensors_ha_status(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
) -> list:
    """Set up the cluster HA status binary sensors."""
    coordinators = config_entry.runtime_data[COORDINATORS]

    # Only present when the optional cluster HA administration credentials
    # are configured and could be authenticated.
    if (
        coordinator := coordinators.get(f"{ProxmoxType.Proxmox}_ha_status")
    ) is None or coordinator.data is None:
        return []

    return [
        create_binary_sensor(
            coordinator=coordinator,
            info_device=device_info(
                hass=hass,
                config_entry=config_entry,
                api_category=ProxmoxType.Proxmox,
            ),
            description=description,
            resource_id="cluster",
            config_entry=config_entry,
        )
        for description in PROXMOX_BINARYSENSOR_HA_STATUS
        if getattr(coordinator.data, description.key, UNDEFINED) is not UNDEFINED
    ]


async def async_setup_binary_sensors_replication(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    only: list[str] | None = None,
) -> list:
    """Set up the per-node replication binary sensors."""
    coordinators = config_entry.runtime_data[COORDINATORS]
    sensors = []

    for node in selected(config_entry, CONF_NODES, only):
        coordinator = coordinators.get(f"{ProxmoxType.Replication}_{node}")
        # A node with no replication jobs gets no entity at all.
        if coordinator is None or coordinator.data is None or not coordinator.data.jobs:
            continue

        sensors.extend(
            create_binary_sensor(
                coordinator=coordinator,
                info_device=device_info(
                    hass=hass,
                    config_entry=config_entry,
                    api_category=ProxmoxType.Node,
                    node=node,
                ),
                description=description,
                resource_id=f"{ProxmoxType.Replication}_{node}",
                config_entry=config_entry,
            )
            for description in PROXMOX_BINARYSENSOR_REPLICATION
        )

    return sensors


async def async_setup_binary_sensors_backup(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    only: list[str] | None = None,
) -> list:
    """Set up the per-node backup run binary sensors."""
    coordinators = config_entry.runtime_data[COORDINATORS]
    sensors = []

    for node in selected(config_entry, CONF_NODES, only):
        coordinator = coordinators.get(f"{ProxmoxType.Backup}_{node}")
        if coordinator is None or coordinator.data is None:
            continue

        sensors.extend(
            create_binary_sensor(
                coordinator=coordinator,
                info_device=device_info(
                    hass=hass,
                    config_entry=config_entry,
                    api_category=ProxmoxType.Node,
                    node=node,
                ),
                description=description,
                resource_id=f"{ProxmoxType.Backup}_{node}",
                config_entry=config_entry,
            )
            for description in PROXMOX_BINARYSENSOR_BACKUP
            # "Backup running" exists for every node; the verdict of the last
            # run only where there has been one.
            if description.key == "running"
            or (
                coordinator.data.runs
                and getattr(coordinator.data, description.key, None) is not None
            )
        )

    return sensors


async def async_setup_binary_sensors_nodes(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    only: list[str] | None = None,
) -> list:
    """Set up binary sensors."""
    sensors = []

    coordinators = config_entry.runtime_data[COORDINATORS]

    for node in selected(config_entry, CONF_NODES, only):
        if f"{ProxmoxType.Node}_{node}" in coordinators:
            coordinator = coordinators[f"{ProxmoxType.Node}_{node}"]
        else:
            continue

        # unfound node case
        if coordinator.data is not None:
            for description in PROXMOX_BINARYSENSOR_NODES:
                if getattr(coordinator.data, description.key, UNDEFINED) != UNDEFINED:
                    sensors.append(
                        create_binary_sensor(
                            coordinator=coordinator,
                            config_entry=config_entry,
                            info_device=device_info(
                                hass=hass,
                                config_entry=config_entry,
                                api_category=ProxmoxType.Node,
                                node=node,
                            ),
                            description=description,
                            resource_id=node,
                        )
                    )

            if f"{ProxmoxType.Update}_{node}" in coordinators:
                coordinator_updates = coordinators[f"{ProxmoxType.Update}_{node}"]
                for description in PROXMOX_BINARYSENSOR_UPDATES:
                    if (
                        getattr(coordinator_updates.data, description.key, False)
                        != UNDEFINED
                    ):
                        sensors.append(
                            create_binary_sensor(
                                coordinator=coordinator_updates,
                                config_entry=config_entry,
                                info_device=device_info(
                                    hass=hass,
                                    config_entry=config_entry,
                                    api_category=ProxmoxType.Update,
                                    node=node,
                                ),
                                description=description,
                                resource_id=node,
                            )
                        )

            for coordinator_disk in coordinators.get(f"{ProxmoxType.Disk}_{node}", []):
                if (coordinator_data := coordinator_disk.data) is None:
                    continue

                for description in PROXMOX_BINARYSENSOR_DISKS:
                    if getattr(coordinator_disk.data, description.key, False):
                        sensors.append(
                            create_binary_sensor(
                                coordinator=coordinator_disk,
                                info_device=device_info(
                                    hass=hass,
                                    config_entry=config_entry,
                                    api_category=ProxmoxType.Disk,
                                    node=node,
                                    resource_id=coordinator_data.disk_id,
                                    cordinator_resource=coordinator_data,
                                ),
                                description=description,
                                resource_id=f"{node}_{coordinator_data.disk_id}",
                                config_entry=config_entry,
                            )
                        )
    return sensors


async def async_setup_binary_sensors_qemu(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    only: list[str] | None = None,
) -> list:
    """Set up binary sensors."""
    sensors = []

    coordinators = config_entry.runtime_data[COORDINATORS]
    ha_resources_coordinator = coordinators.get(f"{ProxmoxType.Proxmox}_ha_resources")

    for vm_id in selected(config_entry, CONF_QEMU, only):
        if f"{ProxmoxType.QEMU}_{vm_id}" in coordinators:
            coordinator = coordinators[f"{ProxmoxType.QEMU}_{vm_id}"]
        else:
            continue

        # unfound vm case
        if coordinator.data is None:
            continue
        for description in PROXMOX_BINARYSENSOR_VM:
            if description.api_category in (None, ProxmoxType.QEMU):
                if getattr(coordinator.data, description.key, UNDEFINED) != UNDEFINED:
                    sensors.append(
                        create_binary_sensor(
                            coordinator=coordinator,
                            config_entry=config_entry,
                            info_device=device_info(
                                hass=hass,
                                config_entry=config_entry,
                                api_category=ProxmoxType.QEMU,
                                resource_id=vm_id,
                            ),
                            description=description,
                            resource_id=vm_id,
                        )
                    )

        if ha_resources_coordinator is not None:
            sensors.append(
                ProxmoxHAManagedBinarySensorEntity(
                    coordinator=ha_resources_coordinator,
                    unique_id=f"{config_entry.entry_id}_{vm_id}_ha_managed",
                    info_device=device_info(
                        hass=hass,
                        config_entry=config_entry,
                        api_category=ProxmoxType.QEMU,
                        resource_id=vm_id,
                    ),
                    description=PROXMOX_BINARYSENSOR_HA_MANAGED,
                    sid=f"vm:{vm_id}",
                )
            )

    return sensors


async def async_setup_binary_sensors_lxc(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    only: list[str] | None = None,
) -> list:
    """Set up binary sensors."""
    sensors = []

    coordinators = config_entry.runtime_data[COORDINATORS]
    ha_resources_coordinator = coordinators.get(f"{ProxmoxType.Proxmox}_ha_resources")

    for container_id in selected(config_entry, CONF_LXC, only):
        if f"{ProxmoxType.LXC}_{container_id}" in coordinators:
            coordinator = coordinators[f"{ProxmoxType.LXC}_{container_id}"]
        else:
            continue

        # unfound container case
        if coordinator.data is None:
            continue
        for description in PROXMOX_BINARYSENSOR_VM:
            if description.api_category in (None, ProxmoxType.LXC):
                if getattr(coordinator.data, description.key, UNDEFINED) != UNDEFINED:
                    sensors.append(
                        create_binary_sensor(
                            coordinator=coordinator,
                            config_entry=config_entry,
                            info_device=device_info(
                                hass=hass,
                                config_entry=config_entry,
                                api_category=ProxmoxType.LXC,
                                resource_id=container_id,
                            ),
                            description=description,
                            resource_id=container_id,
                        )
                    )

        if ha_resources_coordinator is not None:
            sensors.append(
                ProxmoxHAManagedBinarySensorEntity(
                    coordinator=ha_resources_coordinator,
                    unique_id=f"{config_entry.entry_id}_{container_id}_ha_managed",
                    info_device=device_info(
                        hass=hass,
                        config_entry=config_entry,
                        api_category=ProxmoxType.LXC,
                        resource_id=container_id,
                    ),
                    description=PROXMOX_BINARYSENSOR_HA_MANAGED,
                    sid=f"ct:{container_id}",
                )
            )

    return sensors


def create_binary_sensor(
    coordinator,
    resource_id,
    config_entry,
    info_device,
    description,
) -> ProxmoxBinarySensorEntity:
    """Create a binary sensor based on the given data."""
    sensor_class = (
        ProxmoxDiskHealthBinarySensor
        if description in PROXMOX_BINARYSENSOR_DISKS
        else ProxmoxBinarySensorEntity
    )
    return sensor_class(
        coordinator=coordinator,
        unique_id=f"{config_entry.entry_id}_{resource_id}_{description.key}",
        description=description,
        info_device=info_device,
    )


class ProxmoxBinarySensorEntity(ProxmoxEntity, BinarySensorEntity):
    """A binary sensor for reading Proxmox VE data."""

    entity_description: ProxmoxBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        unique_id: str,
        info_device: DeviceInfo,
        description: ProxmoxBinarySensorEntityDescription,
    ) -> None:
        """Create the binary sensor for vms or containers."""
        super().__init__(coordinator, unique_id, description)

        self._attr_device_info = info_device

    @property
    def is_on(self) -> bool:
        """Return the state of the binary sensor."""
        if (data := self.coordinator.data) is None:
            return False

        if not (data_value := getattr(data, self.entity_description.key)):
            return False

        if self.entity_description.inverted:
            return data_value not in self.entity_description.on_value

        return data_value in self.entity_description.on_value

    @property
    def available(self) -> bool:
        """Return sensor availability."""
        return super().available and self.coordinator.data is not None

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the extra attributes of the binary sensor."""
        if self.entity_description.extra_attrs is None:
            return None

        if (data := self.coordinator.data) is None:
            return None

        return {
            attr: getattr(data, attr, False)
            for attr in self.entity_description.extra_attrs
        }


class ProxmoxDiskHealthBinarySensor(ProxmoxBinarySensorEntity, RestoreEntity):
    """Flag UNKNOWN only if this disk previously reported health."""

    _reported_health = False

    @property
    def _health(self) -> str | None:
        """Return the raw disk health, excluding missing values."""
        data = self.coordinator.data
        if data is not None and isinstance(data.health, str):
            return data.health
        return None

    async def async_added_to_hass(self) -> None:
        """Remember reporting across reloads, even when the first poll is UNKNOWN."""
        await super().async_added_to_hass()
        previous = await self.async_get_last_extra_data()
        if previous and previous.as_dict().get("reporting_disk") == self.unique_id:
            self._reported_health = True
        self._record_health()

    @property
    def extra_restore_state_data(self) -> RestoredExtraData | None:
        """Bind the history to the disk in case its entity ID is reused."""
        if self._reported_health:
            return RestoredExtraData({"reporting_disk": self.unique_id})
        return None

    def _record_health(self) -> None:
        """Both passing and failing results establish that health is available."""
        if self.available and (health := self._health) and health.upper() != "UNKNOWN":
            self._reported_health = True

    @callback
    def _handle_coordinator_update(self) -> None:
        """Record new health results before publishing the state."""
        self._record_health()
        super()._handle_coordinator_update()

    @property
    def is_on(self) -> bool:
        """Keep a loss of reporting distinct from a disk that never reported."""
        if (health := self._health) and health.upper() == "UNKNOWN":
            return self._reported_health
        return super().is_on

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Show what Proxmox reported even when the problem sensor is off."""
        return {"health": self._health}


class ProxmoxHAManagedBinarySensorEntity(ProxmoxEntity, BinarySensorEntity):
    """
    Whether a guest is managed by the Proxmox HA stack.

    Backed by the shared ProxmoxHAResourcesCoordinator (a set of resource
    sids) rather than a per-guest coordinator, so `is_on` checks membership
    directly instead of the generic `getattr(data, key)` lookup the other
    binary sensors use.
    """

    entity_description: ProxmoxBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: ProxmoxHAResourcesCoordinator,
        unique_id: str,
        info_device: DeviceInfo,
        description: ProxmoxBinarySensorEntityDescription,
        sid: str,
    ) -> None:
        """Create the HA-managed binary sensor for a VM or container."""
        super().__init__(coordinator, unique_id, description)

        self._attr_device_info = info_device
        self._sid = sid

    @property
    def is_on(self) -> bool:
        """Return whether this guest's sid is in the HA-managed resources."""
        if (data := self.coordinator.data) is None:
            return False
        return self._sid in data

    @property
    def available(self) -> bool:
        """Return sensor availability."""
        return super().available and self.coordinator.data is not None
