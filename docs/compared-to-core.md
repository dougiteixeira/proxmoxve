[← README](/README.md) · [Entities](entities.md) · [Actions](actions.md) · [Hardware sensors](hardware-sensors.md) · [Permissions](permissions.md) · [Behaviour](behaviour.md) · [Troubleshooting](troubleshooting.md) · [Compared with core](#)

# Compared with the core integration

Home Assistant ships its own [Proxmox VE integration](https://www.home-assistant.io/integrations/proxmoxve/). This one grew out of it and has a domain of its own since 6.0, `proxmoxve_custom`, so the two can be set up side by side and the fair question is what you get for the extra install. The table is taken from the core integration's source as of **Home Assistant 2027.1** (beta 0) and from this integration's current release; the core integration is being worked on again, so check its documentation if the column looks out of date.

Both talk to Proxmox through the [aioproxmox](https://github.com/CoMPaTech/aioproxmox) library, and Home Assistant keeps one copy of it for every integration. This one asks for 0.2.1 or later and uses the copy Home Assistant brings along; the core integration asks for 0.2.1 in Home Assistant 2026.12.1 and 0.3.1 from 2027.1, so the two share that copy and can be set up side by side. That is why this one needs 2026.12.1 or later. Up to 2026.11 the core integration uses another library.

Everything the core integration reads or does is here as well, so switching does not take anything away; entity ids differ, so automations built on the core integration need pointing at the new ones.

Legend: ✅ available · ➖ not available · text where it differs.

## Setup and behaviour

| | Core integration | This integration |
|---|---|---|
| Configuration in the UI, token or password | ✅ | ✅ — the realm as a pick-list, LDAP/AD/OpenID typed in |
| Re-authentication and reconfiguration | ✅ | ✅ |
| What is tracked | Everything the credentials can see, always | Your selection of nodes, guests and storages — or everything, with **Track everything automatically** ([details](behaviour.md#tracking-everything-automatically)) |
| New and removed guests picked up at runtime | ✅ | ✅ with automatic tracking |
| A URL in Host (`https://pve.example.com:8006/`) | Taken as the host name, so the connection fails | Refused on the form with a message to enter the name only ([details](troubleshooting.md#failed-to-connect-during-setup)) |
| Polling interval | 60 seconds, fixed | 30, 45, 60, 90 or 120 seconds ([details](behaviour.md#how-often-it-polls)) |
| Sensor states recorded | As Proxmox reports them, with every digit | Rounded to the decimals shown, so an unchanged figure writes no row; whole percent or unrounded as an option ([details](behaviour.md#how-far-sensor-states-are-rounded)) |
| Entity id scheme | Home Assistant's device then name | that, or a prefix and the id before the name ([details](behaviour.md#entity-ids)) |
| Guest renamed in Proxmox | Name follows at the next restart | Name follows at the next poll ([details](behaviour.md#guests-renamed-in-proxmox)) |
| Guest migrated to another node | Device moves to the new node | Device moves to the new node |
| Options after setup | ➖ | ✅ — selection, and an **Advanced configuration** page: physical disks, failed tasks, package updates, polling interval, sensor rounding, guest file, backup storage, entity id scheme, cluster credentials |
| Buttons only where the privilege is held | ✅ | ✅ |
| Repairs naming the missing privilege and path | ➖ | ✅ ([details](permissions.md)) |
| Failover to another cluster node when the configured host is down | ➖ | ✅, across a restart of Home Assistant too, with certificate checks on the nodes are reached by name, and a node that is off is waited for once ([details](behaviour.md#when-the-configured-host-is-down)) |
| Guests and storages on a node that is switched off | Not read while Proxmox reports the node offline | Not read while the cluster reports the node offline |
| A read the proxy could not finish (`596`) | That node's poll fails and the other nodes keep updating; when the cluster-wide read fails, every entity goes unavailable | Repeated once before it does ([details](behaviour.md#when-the-api-is-busy)) |
| A kept-alive connection the proxy closed just as a read went out | That node's poll fails and the other nodes keep updating; when the cluster-wide read fails, every entity goes unavailable | Repeated once on a new connection before it does ([details](behaviour.md#when-the-api-is-busy)) |
| Re-login instead of re-authentication after a node was off for hours | ➖ | ✅ ([details](behaviour.md#nodes-that-are-switched-off-for-a-while)) |
| Diagnostics download | ✅ | ✅ |
| Translations | Home Assistant's | Crowdin, currently 13 languages |

## Cluster

| | Core integration | This integration |
|---|---|---|
| Cluster device with nodes online, guests running, CPU and memory across the cluster | ➖ | ✅ |
| Shared storage tracked once instead of once per node | ➖ | ✅ |
| HA status, arm/disarm HA, guests without backup | ➖ | ✅ with optional cluster credentials |
| Ceph health and usage | ➖ | ✅ |

## Nodes

| | Core integration | This integration |
|---|---|---|
| Status, CPU, cores, memory, disk, uptime | ✅ | ✅ |
| Swap, IO delay, load average, version | ➖ | ✅ |
| Network rate in and out | ✅ | ➖ |
| Last backup, backup status, backup duration | ✅ | ✅ |
| Backup running (for automations that wait) | ➖ | ✅ |
| Package updates as an `update` entity | ✅ (needs `Sys.Modify`) | ✅ (`Sys.Audit` or `Sys.Modify` with `pve-manager` 9.2.31+; older versions require `Sys.Modify`) |
| Pending package count as a sensor | ➖ | ✅ (`Sys.Audit` or `Sys.Modify` with `pve-manager` 9.2.31+; older versions require `Sys.Modify`) |
| Failed tasks of the last 24 h | ➖ | ✅ |
| Replication, subscription, certificate expiry | ➖ | ✅ |
| Hardware temperatures, fans, voltages, power | ➖ | ✅ via [PVE-mods](hardware-sensors.md) |
| Physical disks with SMART, temperature, wearout | ➖ | ✅ |
| ZFS pools | ➖ | ✅ |
| Hardware addresses on the device (merges with network integrations) | ➖ | ✅ |

## Virtual machines and containers

| | Core integration | This integration |
|---|---|---|
| Status, CPU, cores, memory, disk, uptime, network in/out | ✅ | ✅ |
| A container's swap | ✅ | ✅ |
| Hardware addresses on the device (merges with network integrations) | ✅ | ✅ |
| QEMU's finer run states (`paused`, `prelaunch`, `io-error`, …) | ➖ | ✅ |
| CPU as a share of the host | ➖ | ✅ |
| Disk usage from the guest agent | ➖ | ✅ |
| A file read from inside the guest | ➖ | ✅ |
| Snapshot count with names, newest and oldest date | ➖ | ✅ |
| Guest agent answering | ✅ | ✅ |
| Guest IP addresses | ➖ | ✅ |
| Pressure stall information per guest (CPU, IO, memory; waiting and stalled) | ➖ | ✅ ([details](entities.md#virtual-machines-and-containers)) |
| A VM's memory as the host sees it | ➖ | ✅ |
| HA managed | ➖ | ✅ with optional cluster credentials |

## Storage

| | Core integration | This integration |
|---|---|---|
| Used, total, available, percentage | ✅ | ✅ |
| Active, enabled, shared | ✅ | ✅ |
| Which nodes see a shared storage | ➖ | ✅ |

## Actions

| | Core integration | This integration |
|---|---|---|
| Node: reboot, shutdown, start all, stop all, suspend all | ✅ | ✅ |
| Node: Wake on LAN, back up all | ➖ | ✅ |
| VM: start, stop, shutdown, reboot, pause, hibernate, resume, reset, snapshot | ✅ | ✅ |
| Container: start, stop, shutdown, reboot, snapshot | ✅ | ✅ — plus unlock |
| Back up now, per guest | ➖ | ✅ with a [backup storage picked](actions.md#backup-buttons) |
| `proxmoxve_custom.backup` action — guests, nodes or the cluster as target, vzdump's options | ➖ | ✅ |
| Blueprint for a scheduled backup | ➖ | ✅ ([blueprints](../blueprints/readme.md)) |

## Where the core integration is the better fit

If all you want is to see your guests and start or stop them, the core integration does that without installing anything, follows Home Assistant's release cycle, and needs no thought about what to track. This integration is for everything past that: a cluster, hardware, backups, updates, and an integration that stays up when a node does not.
