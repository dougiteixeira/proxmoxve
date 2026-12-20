[← README](/README.md) · [Entities](entities.md) · [Actions](#) · [Hardware sensors](hardware-sensors.md) · [Permissions](permissions.md) · [Behaviour](behaviour.md) · [Troubleshooting](troubleshooting.md) · [Compared with core](compared-to-core.md)

# Actions

## Buttons

Every VM and container gets `Start`, `Stop`, `Shutdown`, `Reboot`, `Unlock`, `Create snapshot` and, with a [backup storage picked](#backup-buttons), `Back up now`; virtual machines additionally `Suspend`, `Resume`, `Hibernate` and `Reset`. Every node gets `Start all`, `Stop all`, `Suspend all`, `Shutdown`, `Reboot`, `Wake on LAN` and `Back up all`. The cluster device gets `Arm HA` and `Disarm HA` with the [optional cluster credentials](entities.md#cluster-ha-administration-advanced-optional).

Button entities are only created when the user or API token configured for the integration has the required permissions to execute the corresponding actions.

During initialization, the integration checks the effective permissions reported by Proxmox VE and determines which action buttons should be available for each resource. If the required permission is missing, the corresponding button will not be created.

For more information about the required permissions, see the [Permissions documentation](permissions.md).

>[!NOTE]
>After changing permissions in Proxmox VE, reload the integration to update the available action buttons. If permissions cannot be retrieved, all buttons are created to preserve backward compatibility.

>[!NOTE]
>All of them are **disabled by default** — a dashboard should not offer a stop button nobody asked for — and are enabled per entity, see [Disabled entities](behaviour.md#disabled-entities).

> [!NOTE]
> The `Create snapshot` button takes a disk-only snapshot (no RAM state) named `homeassistant_<date>_<time>` in your local time, described as "Created by Home Assistant" so it is recognisable in the snapshot list later. It needs `VM.Snapshot` on the guest; snapshots of a running container additionally need a storage that supports them.

> [!NOTE]
> The Wake on LAN button only works if the configured node is in a cluster of two or more nodes. If you want to use WOL on a single Node, use the official `Wake-On-Lan` integration.

## Backup buttons

For a dashboard there are buttons as well: **`Back up now`** on every VM and container, **`Back up all`** on every node. A button cannot ask where to write, so they need the option **Backup storage for the backup buttons** in the integration options — a pick-list of the storages that accept backups, any other name can be typed in. Without a storage picked there are no buttons at all, since `vzdump` would otherwise dump into the node's local directory; and like every other button they exist only where the credentials hold the privilege, `VM.Backup` here. Both run in snapshot mode. Off by default like the other buttons that change things.

## The `proxmoxve_custom.backup` action

The action **`proxmoxve_custom.backup`** starts backup runs the way *Backup now* in the Proxmox interface does. Say what to back up the Home Assistant way, as the action's **target**: a VM or container device backs up that guest, a node device everything the node hosts, the `Proxmox Cluster` device everything on every node — any mix, across nodes. The node each guest lives on is looked up, and one `vzdump` run is started per node. Guests can also be named by id (`vmid`), again from anywhere in the cluster; `node` names a node outright, and `all` on its own means every tracked node.

Existing automations, scripts and blueprints using `proxmoxve.backup` must be updated manually to `proxmoxve_custom.backup`.

The `storage` falls back to the one picked as **Backup storage for the backup buttons** in the integration options, so a call need not repeat it; without either, the node's own default applies. `mode` (`snapshot`, `suspend`, `stop`) and `compress`ion are the node's defaults unless set; `notes` sets the backup's notes template (`{{guestname}}`, `{{vmid}}`, `{{node}}`, `{{cluster}}`) and needs a storage alongside it, as vzdump does. `skip_if_running` leaves a node out while a backup is already running on it — vzdump runs one at a time per node, and a second run would otherwise queue behind the first for as long as it takes.

```yaml
action: proxmoxve_custom.backup
target:
  device_id:
    - 1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d  # a VM
    - 9c0d1e2f3a4b5c6d7e8f9a0b1c2d3e4f  # a node
data:
  mode: snapshot
  skip_if_running: true
```

```yaml
action: proxmoxve_custom.backup
data:
  vmid: [100, 101]
  storage: backups
```

The response lists the runs started — `node`, `upid` and the parameters sent — under `runs`, and the nodes left out under `skipped`. Each node's `Backup running` sensor turns on with the next poll.

The credentials need `VM.Backup` on each guest and `Datastore.AllocateSpace` on the storage; Proxmox's refusal names what is missing, and the action passes that message on. Storage and disk devices cannot be a target and say so.

For a backup on a schedule without writing the automation yourself there is a [blueprint](https://github.com/dougiteixeira/proxmoxve/blob/main/blueprints/readme.md#scheduled-backup): pick the devices, the time and the days, and it does the rest.
