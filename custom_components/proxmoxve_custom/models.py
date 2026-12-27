# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Models for Proxmox VE integration."""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from .const import UNDEFINED

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.helpers.typing import UndefinedType


@dataclasses.dataclass
class ProxmoxNodeData:
    """Data parsed from the Proxmox API for Node."""

    type: str
    cpu: float
    disk_total: float
    disk_used: float
    model: str
    memory_total: float | UndefinedType
    memory_used: float | UndefinedType
    memory_free: float | UndefinedType
    status: str | UndefinedType
    swap_total: float | UndefinedType
    swap_free: float | UndefinedType
    swap_used: float | UndefinedType
    uptime: int | UndefinedType
    version: str
    qemu_on: int
    qemu_on_list: list
    lxc_on: int
    lxc_on_list: list
    sensors: dict[str, float] | None = None
    sensors_raw: str | None = None
    # `wait` from the node status: the share of time the CPUs spent waiting
    # for I/O, on the same 0..1 scale as `cpu`. Proxmox shows it as IO delay.
    io_wait: float | UndefinedType = UNDEFINED
    # Hardware addresses of the node's physical interfaces, read once.
    # Home Assistant merges devices on them, so the node can be the same
    # device as the one a network integration sees.
    mac_addresses: tuple[str, ...] = ()
    # `loadavg` from the node status: 1, 5 and 15 minute averages.
    load_average: tuple[float, float, float] | UndefinedType = UNDEFINED
    # Logical CPUs of the node, from `cpuinfo`.
    cpus: int | UndefinedType = UNDEFINED


@dataclasses.dataclass
class ProxmoxVMData:
    """Data parsed from the Proxmox API for QEMU."""

    type: str
    name: str
    node: str
    cpu: float | UndefinedType
    disk_total: float | UndefinedType
    disk_used: float | UndefinedType
    health: str | UndefinedType
    memory_total: float | UndefinedType
    memory_used: float | UndefinedType
    memory_free: float | UndefinedType
    network_in: float | UndefinedType
    network_out: float | UndefinedType
    status: str | UndefinedType
    locked: bool | UndefinedType
    guest_file_content: str | UndefinedType
    guest_file_path: str | UndefinedType
    uptime: int | UndefinedType
    # Cores the guest may use, and the share of the whole node it is
    # taking right now: `cpu` is relative to the guest's own cores, so a
    # two-core guest at 100% is one twelfth of a twelve-thread node.
    cpus: int | UndefinedType = UNDEFINED
    cpu_of_host: float | UndefinedType = UNDEFINED
    # The guest's snapshots, from `.../snapshot`: how many there are (the
    # `current` pseudo entry not counted), their names newest first, and
    # when the newest was taken. Plain values: they are state attributes.
    snapshots: int | UndefinedType = UNDEFINED
    snapshot_names: list[str] | None = None
    snapshot_latest: datetime | None = None
    snapshot_oldest: datetime | None = None
    # Whether the QEMU guest agent is enabled in the VM's Proxmox config,
    # regardless of whether the first poll could reach it.
    agent_configured: bool = False
    # Whether the QEMU guest agent answers: UNDEFINED when it is not
    # configured for the VM or the credentials may not ask it.
    agent_running: bool | UndefinedType = UNDEFINED
    # The guest's addresses as the agent (VM) or the container reports
    # them: the address to show, every address, and them by interface.
    ip_address: str | UndefinedType = UNDEFINED
    ip_addresses: list[str] | None = None
    interfaces: dict[str, list[str]] | None = None
    # What Proxmox reports of the Linux pressure stall information for the
    # guest's own cgroup, each the average over the last ten seconds in
    # percent. `some` is the share of time at least one task waited,
    # `full` the share where every task did - the latter is the one that
    # means real trouble. For a container this is the workload itself; for
    # a VM it is measured on the host for the VM's process, so it says the
    # host is stalling for that VM, not what the guest OS experiences.
    pressure_cpu_some: float | UndefinedType = UNDEFINED
    pressure_cpu_full: float | UndefinedType = UNDEFINED
    pressure_io_some: float | UndefinedType = UNDEFINED
    pressure_io_full: float | UndefinedType = UNDEFINED
    pressure_memory_some: float | UndefinedType = UNDEFINED
    pressure_memory_full: float | UndefinedType = UNDEFINED
    # The memory the VM costs the host, which is more than what the guest
    # reports using: device models, migration buffers and the like.
    memory_of_host: float | UndefinedType = UNDEFINED
    # Hardware addresses of the VM's configured network interfaces.
    # Home Assistant merges devices on them, so the VM can be the same device
    # as the one a network integration sees.
    mac_addresses: tuple[str, ...] = ()


@dataclasses.dataclass
class ProxmoxLXCData:
    """Data parsed from the Proxmox API for LXC."""

    type: str
    name: str
    node: str
    cpu: float | UndefinedType
    disk_total: float | UndefinedType
    disk_used: float | UndefinedType
    memory_total: float | UndefinedType
    memory_used: float | UndefinedType
    memory_free: float | UndefinedType
    network_in: float | UndefinedType
    network_out: float | UndefinedType
    status: str | UndefinedType
    locked: bool | UndefinedType
    swap_total: float | UndefinedType
    swap_free: float | UndefinedType
    swap_used: float | UndefinedType
    uptime: int | UndefinedType
    # Cores the guest may use, and the share of the whole node it is
    # taking right now: `cpu` is relative to the guest's own cores, so a
    # two-core guest at 100% is one twelfth of a twelve-thread node.
    cpus: int | UndefinedType = UNDEFINED
    cpu_of_host: float | UndefinedType = UNDEFINED
    # The guest's snapshots, from `.../snapshot`: how many there are (the
    # `current` pseudo entry not counted), their names newest first, and
    # when the newest was taken. Plain values: they are state attributes.
    snapshots: int | UndefinedType = UNDEFINED
    snapshot_names: list[str] | None = None
    snapshot_latest: datetime | None = None
    snapshot_oldest: datetime | None = None
    ip_address: str | UndefinedType = UNDEFINED
    ip_addresses: list[str] | None = None
    interfaces: dict[str, list[str]] | None = None
    # What Proxmox reports of the Linux pressure stall information for the
    # guest's own cgroup, each the average over the last ten seconds in
    # percent. `some` is the share of time at least one task waited,
    # `full` the share where every task did - the latter is the one that
    # means real trouble. For a container this is the workload itself; for
    # a VM it is measured on the host for the VM's process, so it says the
    # host is stalling for that VM, not what the guest OS experiences.
    pressure_cpu_some: float | UndefinedType = UNDEFINED
    pressure_cpu_full: float | UndefinedType = UNDEFINED
    pressure_io_some: float | UndefinedType = UNDEFINED
    pressure_io_full: float | UndefinedType = UNDEFINED
    pressure_memory_some: float | UndefinedType = UNDEFINED
    pressure_memory_full: float | UndefinedType = UNDEFINED
    # Hardware addresses of the container's configured network interfaces.
    # Home Assistant merges devices on them, so the container can be the same
    # device as the one a network integration sees.
    mac_addresses: tuple[str, ...] = ()


@dataclasses.dataclass
class ProxmoxStorageData:
    """
    Data parsed from the Proxmox API for Storage.

    `active`, `enabled` and `shared` come from the node's own view of the
    storage (`nodes/{node}/storage`), which the cluster resource list does
    not carry in full. They stay UNDEFINED when that view could not be read.
    """

    type: str
    node: str
    name: str
    content: str | UndefinedType
    disk_used: float | UndefinedType
    disk_total: float | UndefinedType
    active: bool | UndefinedType
    enabled: bool | UndefinedType
    shared: bool | UndefinedType
    # For a shared storage: the nodes that currently list it as available,
    # so the one figure shown says where it can be reached.
    nodes: tuple[str, ...] = ()


@dataclasses.dataclass
class ProxmoxZFSData:
    """Data parsed from the Proxmox API for ZFS."""

    type: str
    node: str
    name: str
    health: str | UndefinedType
    size: float | UndefinedType
    alloc: float | UndefinedType
    free: float | UndefinedType


@dataclasses.dataclass
class ProxmoxUpdateData:
    """
    Data parsed from the Proxmox API for Updates.

    `packages` carries what the update entity needs to describe the pending
    upgrade: each entry has a `package`, `title`, `version` and the `old`
    version it replaces, plus a `proxmox` flag telling Proxmox's own
    packages from the Debian ones.
    """

    type: str
    node: str
    updates_list: list | UndefinedType
    total: float | UndefinedType
    update: bool | UndefinedType
    packages: list[dict[str, str | bool]] = dataclasses.field(default_factory=list)
    proxmox_updates: int = 0
    other_updates: int = 0


@dataclasses.dataclass
class ProxmoxDiskData:
    """Data parsed from the Proxmox API for Disks."""

    type: str
    node: str
    disk_id: str | None
    path: str
    serial: str | None
    model: str | None
    vendor: str | None
    disk_type: str | None
    size: float | UndefinedType
    health: str | UndefinedType
    disk_rpm: float | UndefinedType
    temperature: float | UndefinedType
    temperature_air: float | UndefinedType
    power_cycles: int | UndefinedType
    power_hours: int | UndefinedType
    life_left: int | UndefinedType
    power_loss: int | UndefinedType
    disk_wearout: float | UndefinedType
    wwn: str | None = None


@dataclasses.dataclass
class ProxmoxTaskData:
    """Data parsed from the Proxmox API for Tasks."""

    type: str
    node: str
    failed_count: int
    recent_failures: list[dict[str, str | int]] | UndefinedType
    last_failure_time: int | UndefinedType


@dataclasses.dataclass
class ProxmoxBackupData:
    """
    Data parsed from the Proxmox API about a node's most recent backup run.

    Built from the newest finished `vzdump` task in the node's task log. A
    node that has never run one has `runs` at 0 and the rest UNDEFINED, so
    the platforms can skip creating entities for it.

    `status`, `guests` and `user` are exposed as state attributes, so they
    hold plain values - the UNDEFINED sentinel is not JSON serializable.
    """

    type: str
    node: str
    runs: int
    finished: datetime | UndefinedType
    started: datetime | UndefinedType
    duration: int | UndefinedType
    status: str | None
    guests: str | None
    user: str | None
    # A run in progress right now, from the active task list: whether there
    # is one, since when, and for which guests. Plain values for attributes.
    running: bool = False
    running_since: datetime | None = None
    running_guests: str | None = None


@dataclasses.dataclass
class ProxmoxClusterSummaryData:
    """
    The cluster at a glance, added up from `cluster/resources`.

    CPU is weighted by each online node's core count, so a busy small node
    does not count like a busy large one; memory is the plain sum. Nodes
    that are offline contribute nothing to either. The lists are exposed as
    attributes, so they hold plain values.
    """

    type: str
    nodes_total: int
    nodes_online: int
    nodes_offline: list[str]
    qemu_total: int
    qemu_running: int
    lxc_total: int
    lxc_running: int
    cpu: float | UndefinedType
    memory_total: int | UndefinedType
    memory_used: int | UndefinedType


@dataclasses.dataclass
class ProxmoxHAStatusData:
    """
    Data parsed from the Proxmox API for the cluster HA stack.

    Fields that the API may not report at all (an older pve-ha-manager
    without arm/disarm support, or a cluster whose CRM has never run) are
    UNDEFINED so the platforms can skip creating those entities, while
    fields that are only exposed as state attributes use plain values -
    the UNDEFINED sentinel is not JSON serializable.
    """

    type: str
    armed_state: str | UndefinedType
    resource_mode: str | None
    quorate: bool | UndefinedType
    crm_master: str | UndefinedType
    crm_master_last_seen: datetime | UndefinedType
    crm_master_stale: bool | UndefinedType
    ha_resources_total: int
    ha_resources_error: int
    ha_resources_error_list: list[dict[str, str]]


@dataclasses.dataclass
class ProxmoxCertificateData:
    """
    Data parsed from the Proxmox API for a node's TLS certificate.

    The API also returns the certificate itself in a `pem` field, a few
    kilobytes of it. That is deliberately not kept here: it would end up in
    a state attribute and in every diagnostics dump, and it says nothing a
    sensor can act on.
    """

    type: str
    node: str
    expires: datetime | UndefinedType
    # Exposed as state attributes, so plain values: the UNDEFINED sentinel is
    # not JSON serializable.
    filename: str | None
    subject: str | None
    issuer: str | None


@dataclasses.dataclass
class ProxmoxBackupInfoData:
    """
    Data parsed from the Proxmox API about backup coverage.

    `guests` is exposed as a state attribute, so it holds plain values: the
    UNDEFINED sentinel is not JSON serializable.
    """

    type: str
    guests_without_backup: int
    guests: list[dict[str, str | int]]


@dataclasses.dataclass
class ProxmoxSubscriptionData:
    """
    Data parsed from the Proxmox API for a node's subscription.

    The response also carries `key`, `serverid` and `signature`. None of them
    are kept: they identify the machine and the subscription itself, and would
    otherwise end up in a state attribute and in every diagnostics dump.

    The remaining fields are exposed as state attributes, so they hold plain
    values - the UNDEFINED sentinel is not JSON serializable.
    """

    type: str
    node: str
    status: str | UndefinedType
    level: str | None
    product: str | None
    next_due: str | None


@dataclasses.dataclass
class ProxmoxReplicationData:
    """
    Data parsed from the Proxmox API for a node's replication jobs.

    `failing_jobs` is exposed as a state attribute, so it holds plain values -
    the UNDEFINED sentinel is not JSON serializable.
    """

    type: str
    node: str
    jobs: int
    failing: bool
    oldest_sync: datetime | UndefinedType
    failing_jobs: list[dict[str, str | int]]


@dataclasses.dataclass
class ProxmoxCephData:
    """
    Data parsed from the Proxmox API for a Ceph cluster's health.

    `checks` is exposed as a state attribute, so it holds plain values - the
    UNDEFINED sentinel is not JSON serializable.
    """

    type: str
    health: str | UndefinedType
    checks: list[dict[str, str]]
    # From `pgmap`: bytes used and total across the cluster's OSDs.
    bytes_used: int | UndefinedType = UNDEFINED
    bytes_total: int | UndefinedType = UNDEFINED
