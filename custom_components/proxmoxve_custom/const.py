# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""Constants for ProxmoxVE."""

import logging
from enum import StrEnum

from homeassistant.helpers import typing as ha_typing

try:
    UNDEFINED = ha_typing.Undefined
except AttributeError:
    UNDEFINED = ha_typing.UNDEFINED

DOMAIN = "proxmoxve_custom"
PROXMOX_CLIENTS = "proxmox_clients"
CONF_TOKEN_NAME = "token_name"
CONF_REALM = "realm"
CONF_NODE = "node"
CONF_NODES = "nodes"
CONF_VMS = "vms"
CONF_CONTAINERS = "containers"
CONF_DISKS_ENABLE = "disks_enable"
CONF_TASKS_ENABLE = "tasks_enable"
CONF_UPDATES_ENABLE = "updates_enable"
# The storage the backup buttons write to. Unset means no buttons: vzdump
# without a storage dumps into the node's local directory, which is never
# what a button on a dashboard should do without being asked.
CONF_BACKUP_STORAGE = "backup_storage"
# How entity ids are built: Home Assistant's device-then-name, or the
# extended scheme with a common prefix first and the id before the name.
CONF_ENTITY_ID_SCHEME = "entity_id_scheme"
SCHEME_STANDARD = "standard"
SCHEME_EXTENDED = "extended"
CONF_ENTITY_ID_PREFIX = "entity_id_prefix"
DEFAULT_ENTITY_ID_PREFIX = "pve"
CONF_AUTO_DISCOVERY = "auto_discovery"
# How far a sensor's state is rounded before Home Assistant records it.
# Proxmox reports usage with fifteen digits, so nearly every poll was a new
# state and a new row, while the figure shown did not move.
CONF_SENSOR_ROUNDING = "sensor_rounding"
ROUNDING_DISPLAYED = "displayed"
ROUNDING_WHOLE_PERCENT = "whole_percent"
ROUNDING_NONE = "none"
CONF_GUEST_FILE_PATH = "guest_file_path"
# The addresses the cluster gave for its other nodes, kept in the entry so
# the next start can reach one of them while the configured host is down.
CONF_CLUSTER_HOSTS = "cluster_hosts"
CONF_HA_ADMIN_USERNAME = "ha_admin_username"
CONF_HA_ADMIN_TOKEN_NAME = "ha_admin_token_name"
CONF_HA_ADMIN_PASSWORD = "ha_admin_password"
CONF_HA_ADMIN_REALM = "ha_admin_realm"

GUEST_FILE_READ_MAX_BYTES = 4096

COORDINATORS = "coordinators"
# Callbacks the platforms register so discovery can hand them a resource
# that appeared at runtime: `await callback(api_category, resource_id)`.
RESOURCE_CALLBACKS = "resource_callbacks"
# What this setup actually tracks: the selection from the config entry, or
# with automatic discovery on, whatever the cluster lists. Runtime only, so
# the selection in the entry is never overwritten.
TRACKED = "tracked"
# In hass.data[DOMAIN], per entry and feature: the VMs whose guest agent
# the credentials may not read.
GUEST_AGENT_REFUSALS = "guest_agent_refusals"

DEFAULT_PORT = 8006
DEFAULT_REALM = "pam"
DEFAULT_VERIFY_SSL = True
# A CA bundle to trust on top of the public list and the operating system's
# store, for a cluster with its own CA. Empty for "nothing extra".
CONF_CA_BUNDLE = "ca_bundle"
UPDATE_INTERVAL = 60
# The choices the options offer for it. Proxmox's own pvestatd refreshes
# guest figures about every ten seconds; anything below thirty would mostly
# read the same numbers again.
CONF_UPDATE_INTERVAL = "update_interval"
UPDATE_INTERVAL_CHOICES = (30, 45, 60, 90, 120)
# For everything that changes when a person changes it, rather than on its
# own: a certificate is replaced, a backup job is edited, a subscription is
# entered. Polling those at the usual interval would spend a request a minute
# to learn nothing, and this integration already makes plenty.
SLOW_UPDATE_INTERVAL = 3600
# For what the task log says: a backup finishing or a task failing is
# worth knowing within minutes, not within the minute.
TASKS_UPDATE_INTERVAL = 300
# For a drive's SMART log: temperature, hours, cycles. Proxmox runs smartctl
# for each read, which takes seconds per drive. A drive's health and wearout
# come with the node's disk list, at the usual interval.
SMART_UPDATE_INTERVAL = 300
# How many drives of one node are asked for their SMART log at the same time.
SMART_READS_PER_NODE = 3

LOGGER = logging.getLogger(__package__)

CONF_CONTAINERS = "containers"
CONF_LXC = "lxc"
CONF_NODE = "node"
CONF_NODES = "nodes"
CONF_QEMU = "qemu"
CONF_REALM = "realm"
CONF_VMS = "vms"
CONF_STORAGE = "storage"

PROXMOX_CLIENT = "proxmox_client"
PROXMOX_HA_ADMIN_CLIENT = "proxmox_ha_admin_client"
PROXMOX_PERMISSIONS = "proxmox_permissions"
PROXMOX_HA_ADMIN_PERMISSIONS = "proxmox_ha_admin_permissions"

INTEGRATION_TITLE = "Proxmox VE"
VERSION_REMOVE_YAML = "2025.1"


class ProxmoxType(StrEnum):
    """Proxmox type of information."""

    Proxmox = "proxmox"
    Node = "node"
    QEMU = "qemu"
    LXC = "lxc"
    Storage = "storage"
    Update = "update"
    Disk = "disk"
    Resources = "resources"
    ZFS = "zfs"
    Tasks = "tasks"
    Backup = "backup"
    Certificate = "certificate"
    BackupInfo = "backup_info"
    Subscription = "subscription"
    Replication = "replication"
    Ceph = "ceph"


class ProxmoxCommand(StrEnum):
    """Proxmox commands Nodes/VM/CT."""

    REBOOT = "reboot"
    RESUME = "resume"
    SHUTDOWN = "shutdown"
    START = "start"
    STOP = "stop"
    SUSPEND = "suspend"
    RESET = "reset"
    START_ALL = "startall"
    STOP_ALL = "stopall"
    SUSPEND_ALL = "suspendall"
    HIBERNATE = "hibernate"
    SNAPSHOT = "snapshot"
    BACKUP = "backup"
    BACKUP_ALL = "backup-all"
    WAKEONLAN = "wakeonlan"
    UNLOCK = "unlock"
    ARM_HA = "arm-ha"
    DISARM_HA = "disarm-ha"


class ProxmoxKeyAPIParse(StrEnum):
    """Proxmox key of data API parse."""

    VERSION = "version"
    STATUS = "status"
    UPTIME = "uptime"
    MODEL = "model"
    CPU = "cpu"
    MEMORY_USED = "memory_used"
    MEMORY_TOTAL = "memory_total"
    MEMORY_FREE = "memory_free"
    SWAP_TOTAL = "swap_total"
    SWAP_FREE = "swap_free"
    SWAP_USED = "swap_used"
    DISK_TOTAL = "disk_total"
    DISK_USED = "disk_used"
    HEALTH = "health"
    LOCKED = "locked"
    GUEST_FILE_CONTENT = "guest_file_content"
    GUEST_FILE_PATH = "guest_file_path"
    NAME = "name"
    NETWORK_IN = "network_in"
    NETWORK_OUT = "network_out"
    UPDATE_TOTAL = "total"
    UPDATE_LIST = "updates_list"
    UPDATE_AVAIL = "update"
