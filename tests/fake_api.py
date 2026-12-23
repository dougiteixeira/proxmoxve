# Copyright (c) 2019-2026
# SPDX-License-Identifier: MIT
"""
A Proxmox API that answers each path with its own, realistic response.

The older tests patch `ProxmoxVE.request` to return one guest list for
every path. That passes setup only because the migration a version-1 entry
goes through loses the node name, so the node paths are never really
exercised; give the mock a real node and the disk lookup falls over the
guest list. This fake keeps a route table keyed by the path exactly as the
integration spells it, query string included, and answers the library's
single-attempt request - so the library's own login, ticket renewal and
failover run as they would against a real cluster.

`default_routes()` describes one node, `pve`, with a VM, a container, two
storages, one disk, one ZFS pool, pending updates and a finished backup.
Every value is invented; the shapes follow the Proxmox VE 9 API.
"""

from __future__ import annotations

import copy
import ssl
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from urllib.parse import urlsplit

import aiohttp
from aiohttp.client_reqrep import ConnectionKey
from aioproxmox import _translate_client_errors
from aioproxmox.exceptions import (
    ProxmoxAPIError,
    ProxmoxAuthError,
    ProxmoxNodeUnreachableError,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from aioproxmox import ProxmoxHTTPAuth, ProxmoxVE

NODE = "pve"


def api_error(
    status: int, reason: str, message: str, path: str = ""
) -> ProxmoxAPIError:
    """
    Return what the library raises for an answer with `status`.

    Proxmox puts the reason into the HTTP status line - "Permission check
    failed (/nodes/pve, Sys.PowerMgmt)" - and the library keeps it; the
    three arguments mirror what proxmoxer's ResourceException took, so a
    route table reads the same as before.
    """
    text = message or reason
    return ProxmoxAPIError(status, text, path)


def _as_the_library_raises(error: ProxmoxAPIError) -> Exception:
    """Return the error the library raises for an answer with this status."""
    if isinstance(error, ProxmoxAuthError | ProxmoxNodeUnreachableError):
        return error
    if error.status == 401:
        return ProxmoxAuthError(f"Couldn't authenticate to {error.endpoint}: Code 401")
    if error.status in {595, 596}:
        message = str(error).split(": ", 1)[-1]
        return ProxmoxNodeUnreachableError(error.status, message, error.endpoint)
    return error


def _connection_key(host: str = "192.168.10.101") -> ConnectionKey:
    """Return the connection key an aiohttp connector error wants."""
    return ConnectionKey(
        host=host,
        port=8006,
        is_ssl=True,
        ssl=True,
        proxy=None,
        proxy_auth=None,
        proxy_headers_hash=None,
        server_hostname=None,
    )


def connection_refused(host: str = "192.168.10.101") -> aiohttp.ClientConnectorError:
    """Return the error aiohttp raises for a host that does not answer."""
    return aiohttp.ClientConnectorError(
        _connection_key(host), OSError(111, f"{host} refused the connection")
    )


def _host_of(base_url: str) -> str:
    """Return the host of an API URL, spelled the way the library keeps it."""
    return urlsplit(base_url).netloc.rsplit(":", 1)[0]


def ssl_rejection(host: str = "192.168.10.101") -> aiohttp.ClientSSLError:
    """Return the error aiohttp raises for a certificate it does not accept."""
    return aiohttp.ClientConnectorCertificateError(
        _connection_key(host), ssl.SSLCertVerificationError("self-signed certificate")
    )


NOW = 1767225600  # 2026-01-01 00:00:00 UTC, as the task log would report it

STORAGE_LOCAL = {
    "id": f"storage/{NODE}/local",
    "storage": "local",
    "node": NODE,
    "type": "storage",
    "plugintype": "dir",
    "status": "available",
    "content": "backup,iso,vztmpl",
    "disk": 14_395_699_200,
    "maxdisk": 100_861_726_720,
    "shared": 0,
}
STORAGE_EXT = {
    "id": f"storage/{NODE}/ext",
    "storage": "ext",
    "node": NODE,
    "type": "storage",
    "plugintype": "nfs",
    "status": "available",
    "content": "backup,images",
    "disk": 414_336_409_600,
    "maxdisk": 471_416_549_376,
    "shared": 1,
}
# The same export as the second node lists it: identical figures, other id.
STORAGE_EXT_PVE2 = {**STORAGE_EXT, "id": "storage/pve2/ext", "node": "pve2"}


def guest_resource(kind: str, vmid: int, name: str, status: str = "running") -> dict:
    """Return a guest as `cluster/resources` lists it."""
    return {
        "id": f"{kind}/{vmid}",
        "type": kind,
        "vmid": vmid,
        "name": name,
        "node": NODE,
        "status": status,
        "template": 0,
        "cpu": 0.02,
        "maxcpu": 2,
        "mem": 268_435_456,
        "maxmem": 1_073_741_824,
        "disk": 0 if kind == "qemu" else 911_167_488,
        "maxdisk": 34_359_738_368 if kind == "qemu" else 2_040_373_248,
        "netin": 370_783_656,
        "netout": 117_493_824,
        "diskread": 983_932_928,
        "diskwrite": 100_974_592,
        "uptime": 309_943 if status == "running" else 0,
    }


def qemu_status(vmid: int, name: str, status: str = "running") -> dict:
    """Return a VM as `nodes/{node}/qemu/{vmid}/status/current` reports it."""
    running = status == "running"
    return {
        "vmid": vmid,
        "name": name,
        "status": status,
        "qmpstatus": status,
        "agent": 1,
        "cpu": 0.048 if running else 0,
        "cpus": 4,
        "mem": 3_519_520_768 if running else 0,
        "maxmem": 8_589_934_592,
        "balloon": 8_589_934_592,
        "ballooninfo": {
            "total_mem": 8_150_000_000,
            "free_mem": 4_600_000_000,
            "actual": 8_589_934_592,
        },
        "disk": 0,
        "maxdisk": 34_359_738_368,
        "netin": 90_068_966_355,
        "netout": 31_171_753_430,
        "diskread": 3_157_159_936,
        "diskwrite": 18_522_621_440,
        "uptime": 309_941 if running else 0,
        "pid": 1234 if running else None,
        "ha": {"managed": 0},
        # The host's memory for this VM, and the pressure stall averages
        # Proxmox VE 9 reports per guest. A VM answers with numbers.
        "memhost": 3_750_000_000 if running else 0,
        "pressurecpusome": 0.12,
        "pressurecpufull": 0,
        "pressureiosome": 0.4,
        "pressureiofull": 0.1,
        "pressurememorysome": 0,
        "pressurememoryfull": 0,
    }


def lxc_status(vmid: int, name: str, status: str = "running") -> dict:
    """Return a container as `nodes/{node}/lxc/{vmid}/status/current` reports it."""
    running = status == "running"
    return {
        "vmid": vmid,
        "name": name,
        "status": status,
        "type": "lxc",
        "cpu": 0.0003 if running else 0,
        "cpus": 2,
        "mem": 18_821_120 if running else 0,
        "maxmem": 1_073_741_824,
        "swap": 0,
        "maxswap": 536_870_912,
        # Proxmox cannot see inside a stopped container and reports 0.
        "disk": 911_167_488 if running else 0,
        "maxdisk": 2_040_373_248,
        "netin": 370_783_656,
        "netout": 117_493_824,
        "diskread": 983_932_928,
        "diskwrite": 100_974_592,
        "uptime": 309_943 if running else 0,
        "ha": {"managed": 0},
        # A container answers with strings, which is what Proxmox sends.
        "pressurecpusome": "0.46",
        "pressurecpufull": "0.00",
        "pressureiosome": "0.00",
        "pressureiofull": "0.00",
        "pressurememorysome": "0.00",
        "pressurememoryfull": "0.00",
    }


def default_routes() -> dict[str, Any]:
    """Return a fresh route table for one node with a VM and a container."""
    vm = guest_resource("qemu", 101, "vm-test-101")
    ct = guest_resource("lxc", 100, "lxc-test-100")
    node = {
        "id": f"node/{NODE}",
        "node": NODE,
        "type": "node",
        "status": "online",
        "level": "",
        "cpu": 0.0135,
        "maxcpu": 8,
        "mem": 12_884_901_888,
        "maxmem": 33_567_272_960,
        "disk": 8_589_934_592,
        "maxdisk": 100_861_726_720,
        "uptime": 1_209_600,
    }
    return {
        "cluster/resources": [
            node,
            vm,
            ct,
            STORAGE_LOCAL,
            STORAGE_EXT,
            STORAGE_EXT_PVE2,
            {"id": f"sdn/{NODE}/localnetwork", "type": "sdn", "node": NODE},
        ],
        "access/permissions": {
            "/": {
                "Sys.Audit": 1,
                "Sys.Modify": 1,
                "Sys.PowerMgmt": 1,
                "VM.Audit": 1,
                "VM.PowerMgmt": 1,
                "VM.Snapshot": 1,
                "VM.Backup": 1,
                "VM.Config.Options": 1,
                "Datastore.Audit": 1,
            }
        },
        "nodes": [node],
        f"nodes/{NODE}/status": {
            "cpuinfo": {"model": "AMD Ryzen 5 2400G", "cpus": 8, "sockets": 1},
            "memory": {
                "total": 33_567_272_960,
                "used": 12_884_901_888,
                "free": 20_682_371_072,
            },
            "swap": {"total": 8_589_934_592, "used": 0, "free": 8_589_934_592},
            "rootfs": {
                "total": 100_861_726_720,
                "used": 8_589_934_592,
                "avail": 87_000_000_000,
                "free": 92_271_792_128,
            },
            "uptime": 1_209_600,
            "wait": 0.0042,
            "loadavg": ["0.10", "0.12", "0.09"],
            "kversion": "Linux 6.14.11-2-pve",
            "pveversion": "pve-manager/9.0.6/1234abcd",
        },
        "cluster/status": [
            {
                "id": "cluster",
                "name": "pve-cluster",
                "nodes": 3,
                "quorate": 1,
                "type": "cluster",
            },
            {
                "id": f"node/{NODE}",
                "name": NODE,
                "ip": "192.168.10.101",
                "local": 1,
                "online": 1,
                "type": "node",
            },
            {
                "id": "node/pve2",
                "name": "pve2",
                "ip": "192.0.2.10",
                "local": 0,
                "online": 1,
                "type": "node",
            },
            {
                "id": "node/pve3",
                "name": "pve3",
                "ip": "192.0.2.11",
                "local": 0,
                "online": 1,
                "type": "node",
            },
        ],
        "version": {"release": "9.0", "repoid": "1234abcd", "version": "9.0.6"},
        f"nodes/{NODE}/network": [
            {
                "iface": "vmbr0",
                "type": "bridge",
                "bridge_ports": "nic0",
                "address": "192.0.2.10",
                "cidr": "192.0.2.10/24",
                "active": 1,
            },
            {
                "iface": "nic0",
                "type": "eth",
                "altnames": ["enp0s31f6", "enx02000a0b0c0d"],
                "active": 1,
                "exists": 1,
            },
            {
                "iface": "nic1",
                "type": "eth",
                "altnames": ["enp179s0f0", "enx02000a0b0c0e"],
                "active": 1,
                "exists": 1,
            },
        ],
        f"nodes/{NODE}/version": {
            "version": "9.0.6",
            "release": "9.0",
            "repoid": "1234abcd",
        },
        f"nodes/{NODE}/qemu": [vm],
        f"nodes/{NODE}/lxc": [ct],
        f"nodes/{NODE}/apt/update": [
            {
                "Package": "pve-manager",
                "Title": "Proxmox Virtual Environment Management Tools",
                "Version": "9.0.10",
                "OldVersion": "9.0.6",
                "Origin": "Proxmox",
            },
            {
                "Package": "openssl",
                "Title": "Secure Sockets Layer toolkit - cryptographic utility",
                "Version": "3.5.1-1+deb13u1",
                "OldVersion": "3.5.1-1",
                "Origin": "Debian",
            },
        ],
        f"nodes/{NODE}/certificates/info": [
            {
                "filename": "pve-root-ca.pem",
                "subject": "/CN=Proxmox Virtual Environment/OU=abc/O=PVE Cluster Manager CA",
                "issuer": "/CN=Proxmox Virtual Environment/OU=abc/O=PVE Cluster Manager CA",
                "notbefore": NOW - 86_400 * 30,
                "notafter": NOW + 86_400 * 3650,
            },
            {
                "filename": "pve-ssl.pem",
                "subject": f"/OU=PVE Cluster Node/O=Proxmox Virtual Environment/CN={NODE}.local",
                "issuer": "/CN=Proxmox Virtual Environment/OU=abc/O=PVE Cluster Manager CA",
                "notbefore": NOW - 86_400 * 30,
                "notafter": NOW + 86_400 * 700,
            },
        ],
        f"nodes/{NODE}/subscription": {
            "status": "notfound",
            "message": "There is no subscription key",
            "serverid": "0000000000000000000000000000000A",
            "url": "https://www.example.invalid/pricing",
        },
        f"nodes/{NODE}/replication": [],
        f"nodes/{NODE}/tasks?typefilter=vzdump&source=active&limit=1": [],
        f"nodes/{NODE}/tasks?typefilter=vzdump&source=archive&limit=1": [
            {
                "upid": f"UPID:{NODE}:00001234:0000ABCD:69554B80:vzdump:100,101:root@pam:",
                "node": NODE,
                "type": "vzdump",
                "id": "100,101",
                "user": "root@pam",
                "starttime": NOW - 3600,
                "endtime": NOW - 2400,
                "status": "OK",
            }
        ],
        f"nodes/{NODE}/tasks": [
            {
                "upid": f"UPID:{NODE}:00001235:0000ABCE:69554C00:qmstart:101:root@pam:",
                "node": NODE,
                "type": "qmstart",
                "id": "101",
                "user": "root@pam",
                "starttime": NOW - 1800,
                "endtime": NOW - 1790,
                "status": "OK",
            }
        ],
        f"nodes/{NODE}/disks/list": [
            {
                "devpath": "/dev/sda",
                "by_id_link": "/dev/disk/by-id/ata-SAMSUNG_SSD_S123",
                "serial": "S123",
                "wwn": "0x5002538e40000001",
                "model": "SAMSUNG_SSD_870",
                "vendor": "ATA",
                "type": "ssd",
                "size": 500_107_862_016,
                "health": "PASSED",
                "wearout": 98,
                "rpm": 0,
                "gpt": 1,
                "used": "ZFS",
                "osdid": -1,
            }
        ],
        f"nodes/{NODE}/disks/smart?disk=/dev/sda": {
            "health": "PASSED",
            "type": "ata",
            "attributes": [
                {"id": "9", "name": "Power_On_Hours", "raw": "12345", "value": 99},
                {"id": "12", "name": "Power_Cycle_Count", "raw": "321", "value": 99},
                {"id": "194", "name": "Temperature_Celsius", "raw": "34", "value": 66},
            ],
        },
        f"nodes/{NODE}/disks/zfs": [
            {
                "name": "rpool",
                "health": "ONLINE",
                "size": 498_216_206_336,
                "alloc": 120_000_000_000,
                "free": 378_216_206_336,
                "frag": 5,
                "dedup": 1.0,
            }
        ],
        f"nodes/{NODE}/storage?storage=local": [
            {
                "storage": "local",
                "type": "dir",
                "content": "backup,iso,vztmpl",
                "active": 1,
                "enabled": 1,
                "shared": 0,
                "avail": 86_466_027_520,
                "used": 14_395_699_200,
                "total": 100_861_726_720,
                "used_fraction": 0.1427,
            }
        ],
        f"nodes/{NODE}/storage?storage=ext": [
            {
                "storage": "ext",
                "type": "nfs",
                "content": "backup,images",
                "active": 1,
                "enabled": 1,
                "shared": 1,
                "avail": 57_080_139_776,
                "used": 414_336_409_600,
                "total": 471_416_549_376,
                "used_fraction": 0.8789,
            }
        ],
        f"nodes/{NODE}/qemu/101/status/current": qemu_status(101, "vm-test-101"),
        f"nodes/{NODE}/qemu/101/agent/get-fsinfo": {
            "result": [
                {
                    "name": "sda1",
                    "mountpoint": "/",
                    "type": "ext4",
                    "used-bytes": 12_000_000_000,
                    "total-bytes": 33_000_000_000,
                    "disk": [
                        {"dev": "/dev/sda1", "bus-type": "scsi", "pci-controller": {}}
                    ],
                }
            ]
        },
        f"nodes/{NODE}/lxc/100/status/current": lxc_status(100, "lxc-test-100"),
        # What `.../snapshot` lists: the snapshots, then the `current` pseudo
        # entry for the live state, which is no snapshot.
        f"nodes/{NODE}/qemu/101/snapshot": [
            {
                "name": "before-update",
                "snaptime": 1_757_900_000,
                "description": "Created by Home Assistant",
                "vmstate": 0,
            },
            {"name": "clean-install", "snaptime": 1_757_000_000, "description": ""},
            {"name": "current", "running": 1, "digest": "abc123"},
        ],
        f"nodes/{NODE}/lxc/100/snapshot": [{"name": "current", "digest": "def456"}],
        # What the guest agent and a container report about their addresses.
        f"nodes/{NODE}/qemu/101/agent/network-get-interfaces": {
            "result": [
                {
                    "name": "lo",
                    "hardware-address": "00:00:00:00:00:00",
                    "ip-addresses": [
                        {
                            "ip-address": "127.0.0.1",
                            "ip-address-type": "ipv4",
                            "prefix": 8,
                        },
                        {"ip-address": "::1", "ip-address-type": "ipv6", "prefix": 128},
                    ],
                },
                {
                    "name": "ens18",
                    "hardware-address": "02:00:0a:01:02:03",
                    "ip-addresses": [
                        {
                            "ip-address": "192.0.2.10",
                            "ip-address-type": "ipv4",
                            "prefix": 24,
                        },
                        {
                            "ip-address": "fe80::1ff:fe23:4567:890a",
                            "ip-address-type": "ipv6",
                            "prefix": 64,
                        },
                        {
                            "ip-address": "2001:db8::10",
                            "ip-address-type": "ipv6",
                            "prefix": 64,
                        },
                    ],
                },
            ]
        },
        f"nodes/{NODE}/qemu/101/config?current=1": {
            "net0": "virtio=02:00:0A:01:02:03,bridge=vmbr0",
        },
        f"nodes/{NODE}/lxc/100/config?current=1": {
            "net0": "name=eth0,bridge=vmbr0,hwaddr=02:00:0A:01:02:04,ip=dhcp,type=veth",
        },
        f"nodes/{NODE}/lxc/100/interfaces": [
            {
                "name": "lo",
                "hwaddr": "00:00:00:00:00:00",
                "inet": "127.0.0.1/8",
                "inet6": "::1/128",
            },
            {
                "name": "eth0",
                "hwaddr": "02:00:0a:01:02:04",
                "inet": "192.0.2.20/24",
                "inet6": "fe80::2/64",
            },
        ],
    }


def add_guest(routes: dict[str, Any], kind: str, vmid: int, name: str) -> None:
    """Make a new VM (`qemu`) or container (`lxc`) appear in the route table."""
    resource = guest_resource(kind, vmid, name)
    routes["cluster/resources"].append(resource)
    routes[f"nodes/{NODE}/{kind}"].append(resource)
    status = qemu_status if kind == "qemu" else lxc_status
    routes[f"nodes/{NODE}/{kind}/{vmid}/status/current"] = status(vmid, name)
    routes[f"nodes/{NODE}/{kind}/{vmid}/config?current=1"] = {}
    if kind == "qemu":
        routes[f"nodes/{NODE}/qemu/{vmid}/agent/get-fsinfo"] = api_error(
            500, "Internal Server Error", "QEMU guest agent is not running"
        )


def remove_guest(routes: dict[str, Any], kind: str, vmid: int) -> None:
    """Make a VM or container disappear from the route table."""
    routes["cluster/resources"] = [
        resource
        for resource in routes["cluster/resources"]
        if resource.get("vmid") != vmid
    ]
    routes[f"nodes/{NODE}/{kind}"] = [
        resource
        for resource in routes[f"nodes/{NODE}/{kind}"]
        if resource["vmid"] != vmid
    ]
    routes.pop(f"nodes/{NODE}/{kind}/{vmid}/status/current", None)
    routes.pop(f"nodes/{NODE}/qemu/{vmid}/agent/get-fsinfo", None)


class Answers:
    """
    A route that answers differently each time it is asked.

    For the reads that are repeated: the first answer is the failure, the
    next one what the API would have said. The last answer stands for
    every call after it.
    """

    def __init__(self, *answers: Any) -> None:
        """Take the answers in the order they should come."""
        self._answers = list(answers)

    def next(self) -> Any:
        """Return the next answer, keeping the last one for good."""
        return self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]


class FakeProxmox:
    """Answers `ProxmoxVE._request_once` from a route table."""

    def __init__(self, routes: dict[str, Any] | None = None) -> None:
        """Start with the default routes unless given others."""
        self.routes = default_routes() if routes is None else routes
        self.calls: list[tuple[str, str, dict | None, dict | None]] = []
        # Hosts that refuse every connection, for the failover tests. The
        # host is read off the request, so the same table serves every
        # node of the pretend cluster.
        self.dead_hosts: set[str] = set()
        # Hosts that take a request and never answer it: what is left of a
        # node that was switched off while the connection stood.
        self.silent_hosts: set[str] = set()
        # Hosts whose certificate does not hold the name they are asked by:
        # an ACME certificate names the node, never its address.
        self.ssl_rejecting_hosts: set[str] = set()
        # Hosts that are there but turn the password down (401), or fail the
        # login with another status (503): a `pam` password is set per node.
        self.login_refusing_hosts: set[str] = set()
        self.login_failing_hosts: set[str] = set()
        self.hosts_seen: list[str] = []
        # The hosts a password login was sent to, in order.
        self.logins: list[str] = []
        # Raised on the next POST, for tests of a refused command.
        self.post_error: Exception | None = None

    async def request(  # noqa: PLR0917 - the library's own signature
        self,
        proxmox: ProxmoxVE,
        method: str,
        path: str,
        json_data: dict | None = None,
        params: dict | None = None,
        timeout: float | None = None,  # noqa: ASYNC109 - the library's own
        *,
        base_url: str | None = None,
        credentials: bool = True,
    ) -> Any:
        """
        Answer one request the way the real API would, or refuse it.

        `timeout` is what the library passes for the short probes that ask
        a host whether it is there; the fake answers either way. `base_url`
        comes with a probe of another host: the library asks it by its own
        address and stays where it is, so the answer is that host's.
        `credentials` is False for that probe from aioproxmox 0.2.2 on; the
        fake sends none either way.

        What it raises is turned into what the library's own single
        attempt raises: aiohttp errors become ProxmoxConnectionError and
        its kin, a 401 is a ProxmoxAuthError, and 595 and 596 are
        ProxmoxNodeUnreachableError. A route table can keep spelling them
        the way the API answers.
        """
        url = base_url or proxmox.base_url
        host = proxmox.host if base_url is None else _host_of(base_url)
        with _translate_client_errors(url):
            try:
                return self._answer(host, method, path, json_data, params)
            except ProxmoxAPIError as error:
                translated = _as_the_library_raises(error)
                if translated is error:
                    raise
                raise translated from error

    def _answer(
        self,
        host: str,
        method: str,
        path: str,
        json_data: dict | None,
        params: dict | None,
    ) -> Any:
        """Return the route's answer to a request sent to `host`, or raise it."""
        self.hosts_seen.append(host)
        if host in self.dead_hosts:
            raise connection_refused(host)
        if host in self.silent_hosts:
            raise TimeoutError
        if host in self.ssl_rejecting_hosts:
            raise ssl_rejection(host)
        if method == "GET" and path == "access/ticket":
            # The probe from aioproxmox 0.2.2 on: Proxmox answers it to
            # anyone, with `{"data": null}`. Not a read of the integration.
            return None
        self.calls.append((method, path, json_data, params))
        if method != "GET":
            if self.post_error is not None:
                raise self.post_error
            return f"UPID:{NODE}:0000FFFF:0000FFFF:69554D00:{path.rsplit('/', 1)[-1]}::root@pam:"
        if path not in self.routes:
            msg = f"no fake route for GET {path}"
            raise api_error(404, "Not Found", msg, path)
        answer = self.routes[path]
        if isinstance(answer, Answers):
            answer = answer.next()
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)

    async def login(self, auth: ProxmoxHTTPAuth, **_kwargs: Any) -> None:
        """
        Log in on the host the login is pointed at, or fail there.

        A host that is down fails the login as it fails any request, and a
        host can turn the password down or answer with an error of its own.
        """
        host = _host_of(auth.base_url)
        self.logins.append(host)
        if host in self.dead_hosts:
            raise connection_refused(host)
        if host in self.silent_hosts:
            raise TimeoutError
        if host in self.ssl_rejecting_hosts:
            raise ssl_rejection(host)
        if host in self.login_refusing_hosts:
            msg = (
                f"Couldn't authenticate user to {auth.base_url}/access/ticket: Code 401"
            )
            raise ProxmoxAuthError(msg)
        if host in self.login_failing_hosts:
            raise ProxmoxAPIError(503, "Service Unavailable", "access/ticket")

    def paths(self, method: str = "GET") -> list[str]:
        """Return the paths requested with `method`, in order."""
        return [path for called, path, _, _ in self.calls if called == method]

    @contextmanager
    def patched(self) -> Iterator[FakeProxmox]:
        """Route every request here, the password login included."""
        with (
            patch(
                "aioproxmox.ProxmoxVE._request_once",
                autospec=True,
                side_effect=self.request,
            ),
            patch(
                "aioproxmox.ProxmoxHTTPAuth._get_new_tokens",
                autospec=True,
                side_effect=self.login,
            ),
        ):
            yield self
