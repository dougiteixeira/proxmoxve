# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""
What the configured credentials are allowed to do, read once at setup.

`GET /access/permissions` returns the effective privileges of the user or
token making the call, as a mapping of ACL path to the privileges granted
there - `{"/vms/100": {"VM.PowerMgmt": 1, ...}, "/": {...}}`. Privileges
propagate down the tree, so a grant on `/vms` or `/` covers `/vms/100`
unless propagation was switched off for that ACL, which this does not see.

A button for an action the credentials cannot perform is a button that
can only ever fail. Knowing the privileges beforehand lets setup leave
such buttons out rather than have them raise a repair issue on first use.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import TYPE_CHECKING

from .api import REQUEST_ERRORS, get_api
from .const import LOGGER

if TYPE_CHECKING:
    from aioproxmox import ProxmoxVE
    from homeassistant.core import HomeAssistant

type Permissions = dict[str, dict[str, int]]


class ProxmoxPrivilege(StrEnum):
    """The Proxmox privileges the buttons and the update entity need."""

    VM_POWER = "VM.PowerMgmt"
    VM_SNAPSHOT = "VM.Snapshot"
    VM_CONFIG_OPTIONS = "VM.Config.Options"
    VM_CONFIG_DISK = "VM.Config.Disk"
    SYS_POWER = "Sys.PowerMgmt"
    SYS_CONSOLE = "Sys.Console"
    SYS_AUDIT = "Sys.Audit"
    SYS_MODIFY = "Sys.Modify"
    VM_BACKUP = "VM.Backup"


# Proxmox lists a node's pending updates with Sys.Audit from this
# pve-manager on. Before it, `GET /nodes/{node}/apt/update` takes Sys.Modify.
UPDATES_WITH_SYS_AUDIT_SINCE = (9, 2, 31)
VERSION_PATTERN = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def update_privileges(version: str | None) -> tuple[ProxmoxPrivilege, ...]:
    """
    Return the privileges, any one of them, that read a node's pending updates.

    `version` is the node's pve-manager version, as `nodes/{node}/version`
    gives it. Where it is not known, both count: not knowing is not the
    same as not being allowed, and a refused read still raises the repair.
    """
    match = VERSION_PATTERN.match(version or "")
    if match is None or (
        tuple(int(part) for part in match.groups()) >= UPDATES_WITH_SYS_AUDIT_SINCE
    ):
        return (ProxmoxPrivilege.SYS_AUDIT, ProxmoxPrivilege.SYS_MODIFY)
    return (ProxmoxPrivilege.SYS_MODIFY,)


async def async_fetch_permissions(
    hass: HomeAssistant, proxmox: ProxmoxVE
) -> Permissions | None:
    """
    Read the effective privileges of the credentials behind `proxmox`.

    Returns None when they cannot be read, and the caller then gates
    nothing: not knowing is not the same as not being allowed, and the
    repair issue on a failed command still covers that case.
    """
    try:
        result = await get_api(proxmox, "access/permissions")
    except REQUEST_ERRORS as error:
        LOGGER.debug("Could not read the credentials' permissions: %s", error)
        return None

    if not isinstance(result, dict):
        LOGGER.debug("Unexpected answer for access/permissions: %s", type(result))
        return None
    return {
        str(path): {str(name): int(value) for name, value in privileges.items()}
        for path, privileges in result.items()
        if isinstance(privileges, dict)
    }


def is_granted(permissions: Permissions, path: str, privilege: str) -> bool:
    """
    Return whether `privilege` holds at `path`, or at any ACL path above it.

    Walks `/vms/100` -> `/vms` -> `/`, which is how a grant propagates.
    """
    parts = path.strip("/").split("/") if path.strip("/") else []
    candidates = ["/" + "/".join(parts[:depth]) for depth in range(len(parts), 0, -1)]
    candidates.append("/")
    if privilege in permissions.get(candidates[0], {}):
        return True
    return any(permissions.get(c, {}).get(privilege) == 1 for c in candidates[1:])


def is_granted_anywhere_below(
    permissions: Permissions, path: str, privilege: str
) -> bool:
    """
    Return whether `privilege` holds at `path`, above it, or on anything under it.

    For the bulk node actions: `startall` starts every guest the credentials
    may start, so a grant on a single guest is enough for the button to do
    something.
    """
    if is_granted(permissions, path, privilege):
        return True
    prefix = path.rstrip("/") + "/"
    return any(
        privilege in privileges
        for acl_path, privileges in permissions.items()
        if acl_path.startswith(prefix)
    )
