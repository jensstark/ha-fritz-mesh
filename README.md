# FRITZ!Mesh for Home Assistant

[Deutsch](README.de.md)

Shows the **WLAN quality per device** from the mesh list of a FRITZ!Box: which
access point (FRITZ!Box or FRITZ!Repeater) a client uses, on which band, with
which signal and data rate, how many clients each access point serves, and how
each repeater is connected (LAN, or WLAN with signal and rate per radio).

It complements the built-in **FRITZ!Box Tools** integration and creates no
device trackers; both can stay installed and may use the same FRITZ!Box user.

## Requirements

- Home Assistant 2026.10 or newer (the config flow uses `probatio` schemas, which
  the flow helpers are typed for from 2026.10 on)
- A FRITZ!Box as mesh master with TR-064 enabled (Home Network → Network →
  Network Settings → "Allow access for applications"). Tested with a FRITZ!Box
  7590 (FRITZ!OS 8.51) and FRITZ!Repeater 2700, 3000 and 6000.
- A FRITZ!Box user. The one used by FRITZ!Box Tools works.

## Installation

### Marketplace (HACS)

1. **Settings → Marketplace → ⋮ → Add from link**:
   `https://github.com/jensstark/ha-fritz-mesh`, type **Integration**.
2. Install *FRITZ!Mesh* and restart Home Assistant.

### Manual

Copy `custom_components/fritz_mesh` to `/config/custom_components/` and restart
Home Assistant.

## Configuration

**Settings → Devices & services → Add integration → FRITZ!Mesh**:

| Field | Meaning |
|---|---|
| Host | Host name or IP address of the FRITZ!Box (mesh master) |
| TR-064 port | 49000 unless changed |
| User name, password | FRITZ!Box user |

The setup reads the mesh list once (10–15 s) and then asks which **clients**
get sensors. Options (⋮ → Configure): polling interval (default 5 minutes,
1–60) and the client selection. Deselecting a client deletes its sensors.

## Entities

One device per access point (FRITZ!Box and every repeater):

| Entity | Meaning |
|---|---|
| WLAN clients 2.4 GHz / 5 GHz / 6 GHz | Connected clients per band the access point serves |
| Backhaul | Repeaters only: `lan` or `wlan`; attributes: node it is connected to, number of links. A repeater cabled through a switch counts as `lan` with the mesh node behind the switch as parent. When a repeater moves from WLAN to LAN, its old WLAN backhaul sensors stay unavailable; delete them if you do not need them. |
| Backhaul *radio* signal | WLAN backhaul, per radio (e.g. "5 GHz (2)" for the second 5 GHz radio): signal in dBm as the node above receives the repeater; attribute `signal_repeater` for the other direction |
| Backhaul *radio* data rate / Backhaul LAN data rate | Mbit/s towards the repeater; attribute `upload` for the other direction |

One collective device **WLAN clients** with four sensors per chosen client:

| Entity | Meaning |
|---|---|
| *client* access point | Name of the access point; attributes: connected, channel, channel width, guest network, SNR, last connection, MAC |
| *client* band | 2.4 / 5 / 6 GHz |
| *client* signal | dBm, as the access point receives the client |
| *client* data rate | Mbit/s from the access point to the client; attribute `upload` |

While a client is not connected (e.g. a sleeping e-paper display), its values
are *unknown* and the attribute `connected` is `false`.

Example (dashboard card or automation trigger): notify when the wallbox drops
below −80 dBm, or show which repeater the robot mower uses.

## How data is updated

- The setup does **not** contact the FRITZ!Box: building the TR-064 connection
  (about 5 s) and reading the mesh list (7–8 s with ~60 nodes) run in the
  background once Home Assistant has started. The FRITZ!Box is busy during the
  start (FRITZ!Box Tools sets up there), and other integrations do not wait.
  Until the first refresh the sensors are unavailable.
- Afterwards the mesh list is read every polling interval, in the executor.
- A refused login starts the reauthentication.

## Known limitations

- Repeaters report neither the client's upload rate nor the SNR; these are
  only available for clients of the FRITZ!Box itself.
- `rx`/`tx` in the mesh list are taken as seen from the access point; AVM does
  not document this.
- Since Home Assistant 2026.8 a device belongs to a single integration entry, so
  the sensors cannot be attached to the devices of FRITZ!Box Tools or of the
  clients' own integrations; the access points therefore appear as separate
  devices, the clients on one collective device.
- A repeater removed from the mesh keeps its unavailable device until you
  delete it.

## Troubleshooting

- *Cannot connect*: check host, port and that TR-064 access is allowed.
- *Invalid authentication*: check the user and its rights in the FRITZ!Box.
- Diagnostics (integration → ⋮ → Download diagnostics) contain the mesh
  structure without names, MAC or IP addresses.

## Removal

Settings → Devices & services → FRITZ!Mesh → ⋮ → Delete, then remove the
integration in HACS (or delete `custom_components/fritz_mesh`).

## License

MIT
