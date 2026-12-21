# Architecture

This page is for developers. It explains how Quartermaster is put together: the processes it runs as, the threads
inside the app, how a sighting becomes a row in a WiGLE log, and where each part of the code lives. The
[user guide](guide/README.md) explains what the app does. [CONTRIBUTING.md](../CONTRIBUTING.md) explains how to run
the tests and build the packages.

## Design principles

- **One codebase, two devices.** The CardputerZero (320×170 framebuffer and keyboard) and the DIY Raspberry Pi with a
  Waveshare LCD HAT (128×128 or 240×240, joystick and three buttons) run the same Python package. Only the display,
  the input and the layout of a screen differ. Everything below the UI is shared.
- **The app runs unprivileged.** Anything that needs `CAP_NET_ADMIN` or `CAP_NET_RAW` goes through a small helper
  that systemd starts on demand, with a fixed command set and every argument checked.
- **A wardrive never stops for an error.** Every worker loop catches unexpected errors, records them once a minute
  at most in `errors.log` (`system.faults.note`), and carries on. A crash or a power cut loses at most a few seconds of
  rows: logs are written as journals and finished on the next start.
- **Hardware is found, not configured.** Wi-Fi adapters, GPS receivers, the Cap LoRa-1262 and RTL-SDR sticks are
  detected from sysfs, `iw` and the data they send. Nodes are the one exception: they are added by hand.
- **No third-party runtime dependencies beyond the OS.** The app uses Python's standard library, Pillow, pyserial
  and what Debian ships (BlueZ over D-Bus, NetworkManager, `iw`, `aplay`). numpy is used only to synthesize alert
  tones.

## Processes

```mermaid
flowchart LR
    subgraph user["App user (unprivileged)"]
        app["quartermaster<br/>python3 -m quartermaster"]
        mon["Deep scan frame reader<br/>(radio.monitor.run, spawned process)"]
        aplay["aplay<br/>(alert tones)"]
        rtl["rtl_adsb<br/>(aircraft)"]
    end
    subgraph root["systemd"]
        sock["quartermaster-radio.socket<br/>/run/quartermaster/radio.sock"]
        radiod["quartermaster-radio.service<br/>packaging/radiod.py<br/>CAP_NET_ADMIN, CAP_NET_RAW only"]
    end
    bluez["BlueZ (D-Bus)"]
    nm["NetworkManager / iw"]
    app -- "JSON commands" --> sock --> radiod
    radiod -- "monitor frames" --> app
    app -- "pipe" --> mon
    app --> aplay
    app --> rtl
    app -- "scan only, never connects" --> bluez
    app -- "scan requests and results" --> nm
```

| Process | Started by | Why it is separate |
| --- | --- | --- |
| `quartermaster` | The CardputerZero launcher, or `quartermaster@<user>.service` on a DIY Pi | The app: UI, scanning, logging, uploads |
| Radio helper (`packaging/radiod.py`) | systemd socket activation, as a dynamic user | Privileged radio operations: monitor interfaces, managed scan reservations, direct scans, radio tuning and the 6 GHz node modes. Cleanup restores the changes it owns; unconfirmed restoration remains journaled for recovery instead of being reported as complete |
| Deep scan frame reader (`radio.monitor.run`) | `multiprocessing` with the `spawn` context | Parsing 802.11 frames is CPU-bound; a process of its own keeps the screen and the managed scans smooth |
| USB connection worker (`radio.autoconnect`) | Wardrive, or shared/explicit USB scanning in Recon, as the app user | Temporarily pauses NetworkManager device auto-connect on eligible disconnected USB scanners; restores its changes on normal stop or loss of the app's socket. It never changes saved connection profiles or scan requests |
| Managed scan worker (`radio.managed_scan`) | A shared-channel or explicitly restricted USB scan worker, as the app user | Owns one temporary NetworkManager Managed lease and the matching exclusive helper session. Orders scan completion, helper cleanup and management restoration, with a private recovery journal |
| `rtl_adsb`, `rtl_test`, `rtl_fm`, `aplay`, `pw-play` | The app | Existing tools are used for the RTL-SDR and the sound card, so neither runs inside Python. One program at a time reads the stick |

## Threads inside the app

The USB connection coordinator queues adapter snapshots from Wardrive and shared or explicit USB choices in Recon. Its worker verifies USB
identity, NetworkManager's unique bus owner and device object, disconnected state and IPv4/IPv6 default
routes before reserving an adapter. It leaves built-in, connected and routed interfaces alone. A private
per-user journal records a change before it is attempted. Recovery checks the boot and device identities
before restoring it. The worker uses existing authorization. Unavailable control does not grant shared
ownership; an explicit subset waits for the required hold. Independent fallback requires confirmed cleanup. Restoration has an explicit result; a pending
record is not treated as a successful restore.
The control is NetworkManager's device-level
[`Autoconnect` property](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.Device.html#gdbus-property-org-freedesktop-NetworkManager-Device.Autoconnect),
which is separate from a saved connection profile's `connection.autoconnect` setting.

All Channel priority modes now use `radio.shared_scan` to allocate exact enabled frequency shares to
eligible USB radios and verified supported native nodes. Auto repeatedly scans the full assigned shares;
Popular adds visits within each eligible USB share, and the mixed mode selects one USB for revisits when
at least two eligible USB radios participate. The old `shared` setting aliases Auto. The earlier
`radio.allocation` / `radio.scan_roles` fixed high-band proposal remains detached: the current planner
uses actual capabilities, explicit limits and fresh receipts, not an unconditional 5/6 GHz USB rule.

Built-in Wi-Fi keeps ordinary NetworkManager scanning and internet access. Its completed-scan evidence
can remove duplicate work from other participants without taking control of its association. Stock
hardware alone requires no USB lease or history read. Supported native wireless leaves use correlated
`coord1` receipts through a compatible hub; `nodes.coordination` fences their plan, recording, hub and leaf
incarnations and bounds the Wi-Fi lease. Legacy and third-party wireless nodes retain independent scanning.
Neither hub traffic nor an observation alone is replacement-coverage evidence. Monitor and direct-scan modes keep
their existing owners and bypass exact sharing rather than being disabled. Radio tuning uses the same
exclusive owner as a shared scan, with a nested restoration record and no competing tuning lease. Physical capability reports
are never rewritten. LoRa-only recordings do not construct a Wi-Fi coordinator.

Explicit preferences follow stable hardware identity through `system.radio_choices`. They constrain
the shared allocator instead of excluding a radio from it. Auto and All supported bands admit supported
enabled frequencies; a band subset remains a hard limit. Shared participants have one managed owner,
and `radio.selected_scan.shared_owned` prevents a second selected-band reservation. Independent selected
scanning remains the fallback only after shared ownership is restored. Explicit adapters remain excluded
from the monitor planner. A selected subset never silently falls back to excluded bands. The ownership
and recovery machinery also handles unfinished leases from earlier builds.

Channel handoffs expand surviving work before reducing old shares. Full and priority requests carry the
current assignment generation and request token. A priority completion cannot qualify or renew evidence
for a complete share. Stop fences new ownership and retries before scanners finish, and late discovery
is checked against its original activity. The [allocation design](design/shared-channels.md) and
[visit scheduling design](design/coordinated-scanning.md) describe the bounded transitions. Historical
reports retain their old policy meaning; they are not reconstructed as new coordinated plans.

Acquisition first confirms the connection worker's hold, then starts a separate same-user worker. It
journals the exact USB kernel identity before setting the runtime NetworkManager Managed property false.
The radio helper's `exclusive_scan_v1` feature reserves the physical radio across clients and verifies
that the interface is unassociated, unrouted and unmanaged. The interface remains a normal wireless
interface; no monitor interface is created. The helper subscribes to scan multicast events before
triggering the scan, accepts completion only for its own interface index, then dumps the scan cache.
This avoids the combined `iw scan` command accepting another radio's completion event.

An exclusive scan request and a start request are journaled before being sent. Missing replies are
uncertain outcomes, not permission to replay or change ownership. Normal cleanup waits for matching
completion or a checked kernel-idle result before restoring link state and NetworkManager management.
If cleanup cannot be proved, only the affected scanner waits and its recovery record is retained.
The helper also journals its link-state changes. On Wardrive or Recon startup, pending recovery runs even
if the adapter now uses Auto. This includes leases left by the earlier automatic split. The worker re-resolves NetworkManager names against the same
USB kernel identity: some NetworkManager versions preserve an explicit unmanaged state across a service
restart. A new daemon name alone does not prove restoration.

The connection worker can reapply its own Autoconnect hold to an unmanaged device only when the separate,
private managed-scan journal verifies that exact device. This handles a NetworkManager restart resetting
Autoconnect while management is still leased. Returning to ordinary scanning during a recording requires
that hold to be confirmed again. Stop and application-exit recovery restore normal connection eligibility.
None of these workers installs new authorization rules or changes a saved network profile.

Ordinary NetworkManager requests use `radio.nm_scan.Requester`: a private connection per adapter sends
the same empty `RequestScan` options as an ordinary rescan. Connections are not shared across adapters.
Only pre-send failure or an explicit unsupported-method rejection permits immediate command-line
fallback; uncertain requests follow the existing completion and retry deadlines. `ScanEvents` uses
generation-checked condition notifications to wake the waiting adapter without the old 100 ms polling
delay. Partial observations, freshness checks and GPS placement retain their existing path. A shorter
software wait is not proof of a shorter physical scan or a larger network count.

The main thread owns the screen and the keyboard. Everything that waits on a radio, a file or the network has its
own daemon thread. Results reach the UI through state the screens read each frame, or through `App.call_soon`, which
runs a function on the main thread.

| Thread | Owner | Job |
| --- | --- | --- |
| main | `ui.app.App.run` | Read keys, update the current screen, draw a frame when something changed |
| `gps` | `logbook.gnss.GPS.run` | Find the GPS port, read NMEA, keep the latest fix |
| `hardware` | `ui.app.HardwareWatch` | Notice adapters and GPS receivers being plugged in or out |
| `wifi-<iface>`, `wifi-events` | `radio.wifi.WifiFleet` | One scan loop per adapter, driven by kernel scan events, with polling as the fallback |
| `ble`, `recon-ble` | `modes.engine.Wardrive`, `modes.recon_engine.Recon` | Bluetooth LE discovery through BlueZ |
| `wardrive-housekeeping` | `modes.engine.Wardrive` | Sync the log, flush extremes, rotate parts, follow adapters |
| `drive-alerts` | `alerts.drive_watch.DriveWatch` | Grade the sightings that may matter, at low priority |
| `nodes`, `node-<port>` | `nodes.esp32.NodeManager` | Serial links to ESP32 nodes and the channel plan between them |
| `lora` | `lora.mesh.Listener` | Meshtastic and MeshCore on the Cap LoRa-1262 |
| `aircraft`, `rtl_adsb` | `aircraft.adsb.Receiver` | Mode S frames from an RTL-SDR stick |
| `stick` | `sdr.runner.Broker` | Start one tool at a time on the RTL-SDR stick outside a wardrive, and end it the polite way. While Listen plays, it also reads the radio's sound and hands it to the player |
| `listen-rec` | `sdr.listen.Recorder` | Write a recording to the SD card, so that the card never holds up the radio |
| `uploader` | `online.uploads.Uploader` | Send finished logs once the device is online |
| `tones` | `alerts.tones.ToneQueue` | Play alert sounds one at a time |

Two rules keep this safe:

- Shared state is guarded by a lock in the object that owns it, and threads hand data on through queues or sinks.
- A module is always brought in with `import`, never looked up in `sys.modules` from another thread, because a
  module another thread is still importing is only half there. The import lock makes `import` wait for it.

## From a sighting to a log row

```mermaid
flowchart LR
    wifi["radio.wifi.WifiFleet<br/>iw / NetworkManager"] --> sink
    ble["radio.ble.BleScanner<br/>BlueZ"] --> sink
    deep["radio.deepscan.DeepScan<br/>monitor frames"] --> sink
    nodes["nodes.esp32.NodeManager<br/>ESP32 nodes"] --> sink
    gps["logbook.gnss.GPS"] -- "fix" --> sink
    sink["modes.engine.Wardrive<br/>place, filter, count"] --> tracker["logbook.tracker.Tracker<br/>one record per device"]
    tracker --> wigle["logbook.wigle.WigleWriter<br/>WigleWifi-1.6 CSV"]
    sink --> watch["alerts.drive_watch.DriveWatch<br/>Drive Alerts"]
    wigle --> logs[("~/quartermaster/logs")]
    logs --> up["online.uploads.Uploader"] --> sites["WiGLE, WDGWars, Wardrift"]
```

1. Each scanner hands a batch of networks or devices to the wardrive's sink, tagged with the adapter that heard them.
2. `modes.engine.Wardrive` stamps the batch with the GPS fix. A node that reports late says how late, and the fix
   nearest that moment is used, its accuracy widened by the distance driven since.
3. Nothing counts until the first usable fix: the timer, the counters and the log all start there.
4. `logbook.tracker.Tracker` keeps one record per device with its strongest and weakest sighting, and decides which
   sightings earn a row. By default a device gets two rows: its closest pass and the far edge of its range.
5. `logbook.wigle.WigleWriter` writes rows only with a fresh fix and a sane UTC time, because WiGLE discards rows
   without them. The log is a hidden journal while it is written, split into parts at 8 MB so every site accepts it,
   and renamed when finished. A journal found at start is finished by `modes.engine.recover`.
6. `online.uploads.Uploader` sends finished logs over verified HTTPS and keeps a ledger of which site has which file.

Recon (`modes.recon_engine.Recon`) uses the same scanners and the same classifier (`alerts.recon`) as Drive Alerts,
but writes no WiGLE log. `system.ownership` makes sure only one of the two modes owns the radios at a time.

## Code map

Every module lives in one of twelve packages, and the packages form layers. A package may use any package in a lower
layer, never one beside it or above it.

The bottom `vendor` layer contains pinned, separately licensed upstream code.
It cannot import Quartermaster modules. The optional CardputerZero Companion
worker uses the Pingequa SYNC-2W engine from this layer; the surrounding `nodes`
adapter owns approval, process lifetime, record boundaries and diagnostics.
The engine and its MIT notices are excluded from other platform packages.

```mermaid
flowchart TD
    L6["ui<br/>screens, drawing, the display and keys of each device"] --> L5
    L5["modes<br/>the wardrive and Recon"] --> L4
    L4["online<br/>uploads, keys, stats, update checks, phone setup"] --> L3
    L3["lora: the Cap LoRa-1262 and mesh nodes &nbsp;·&nbsp; nodes: ESP32 nodes and the 6 GHz node modes &nbsp;·&nbsp; sdr: tools on the RTL-SDR stick"] --> L2
    L2["aircraft: RTL-SDR and Mode S &nbsp;·&nbsp; alerts: Drive Alerts, the classifier, tones"] --> L1
    L1["logbook: GPS, device records, WiGLE logs &nbsp;·&nbsp; radio: Wi-Fi, Bluetooth, monitor mode"] --> L0
    L0["system<br/>settings, faults, hardware, power, which mode owns the radios"]
```

| Package | Modules | Responsibility |
| --- | --- | --- |
| `system` | `config`, `faults`, `names`, `ownership`, `hardware`, `power`, `powerguard`, `selfupdate`, `sticks` | Settings on disk, error notes, safe display of names heard on the air, which mode owns the radios, hardware discovery, the battery and the 5 V rails, USB power budgeting, noticing an update |
| `logbook` | `gnss`, `tracker`, `wigle` | GPS from any receiver, one record per device with its strongest and weakest sighting, the WigleWifi-1.6 log format and its journals |
| `radio` | `wifi`, `ble`, `deepscan`, `monitor`, `vendor_prefixes`, `planner`, `helper_client` | Managed Wi-Fi scans on every adapter, Bluetooth LE, monitor-mode listening and its frame parser, the maker address prefixes Recon and Deep scan look up, sharing channels between radios, the client of the privileged helper |
| `aircraft` | `adsb`, `mode_s`, `skyview` | The RTL-SDR receiver, Mode S and ADS-B decoding, the aircraft viewer |
| `alerts` | `drive_watch`, `recon`, `dragon_link`, `tones` | Recognizing surveillance devices, Drive Alerts, a Dragon Detector on USB, alert sounds |
| `lora` | `sx1262`, `mesh`, `meshpackets`, `lorawan` | The Cap LoRa-1262 radio, Meshtastic and MeshCore nodes, LoRaWAN operators |
| `sdr` | `runner`, `check`, `listen`, `bands` | The one tool at a time that may read the RTL-SDR stick outside a wardrive, the stick check, one frequency heard through the speaker, the names of what is heard on a frequency |
| `nodes` | `esp32`, `flasher`, `biscuit`, `jcmk` | ESP32 nodes over USB serial, flashing them, and the two modes in which Quartermaster is itself a 6 GHz node |
| `online` | `uploads`, `accounts`, `stats`, `sitelogos`, `updates_check`, `setup_server`, `qr` | Uploads, upload keys, your standing on each site, update checks, the phone setup page and its QR code |
| `modes` | `engine`, `recon_engine` | The two modes that own the radios: the wardrive, which logs, and Recon, which only watches |
| `ui` | `app`, `screens`, `*_screen(s)`, `square`, `gfx`, `icons`, `splash`, `display`, `hat`, `keys` | Navigation and the main loop, every screen, the square HAT layouts, themes and drawing, the CardputerZero framebuffer, the Waveshare HATs, keyboard input mapped to logical keys |

`__main__` sits above all of them: it parses the arguments, opens the display and input of the device, starts the
GPS and runs the app.

`tests/test_architecture.py` holds these rules: every package has its layer, no package imports from above, every
import names the module it comes from, and every module starts with a docstring that says what it is for. The one
exception is `system.config`, which reads the catalogs of alert kinds and tones it checks settings against when a
setting is loaded, not when it is imported.

### Screens

Every screen is a subclass of `ui.screens.Screen`. It draws into the content area of a `ui.gfx.Canvas` in
`render`, handles logical keys (`up`, `down`, `ok`, `esc` and letters) in `handle`, and sets `refresh` to say how
often it needs a new frame. `ui.app.App` keeps a stack of screens, draws the status bar, banners and key hints
around the current one, and pushes a `Modal` such as `Confirm` or `TextInput` on top when it asks something.

`ui.screens` is a package with one module per part of the menu (`home`, `wardrive`, `hardware`, `logs` with its
`report` and the upload sites in `uploads`, `settings`, `nodes`, `about`), the shared `base` and the `dialogs`. Its `__init__` names every screen, so the app
opens one as `screens.Settings`. A feature with screens of its own keeps them beside it: `recon_screens`,
`radio_screens`, `sky_screens`, `stats_screen`, `node_screen`, `biscuit_screen` and `jcmk_screen`.

On a DIY Pi the same screens run, and `ui.square.SquareUI` gives the ones that need it a layout of their own for the
square HAT screens. Words that differ on the Pi (button names instead of key letters) come from the `PI_WORDS`
tables and the `diy` flags fed from `app.square`. Themes recolor every canvas as it is drawn, so screens name colors
from `ui.gfx` and never mix their own.

## State on disk

| Path | Written by | Contents |
| --- | --- | --- |
| `~/.config/quartermaster/config.json` | `system.config` | Settings |
| `~/.config/quartermaster/accounts.json` | `online.accounts` | Upload keys, readable only by the user |
| `~/quartermaster/logs/` | `modes.engine`, `logbook.wigle` | WiGLE logs, summaries, aircraft and mesh files. Dot files are journals still being written |
| `~/quartermaster/recon/`, `aircraft/`, `listen/` | `modes.recon_engine`, `alerts.drive_watch`, `aircraft.skyview`, `sdr.listen` | Recon findings, Drive Alerts, aircraft captures, Listen recordings |
| `~/quartermaster/uploads.json` | `online.uploads` | Which site already has which file |
| `~/quartermaster/errors.log` | `system.faults` | Unexpected errors, capped at 200 KB |

`QUARTERMASTER_HOME`, `QUARTERMASTER_CONFIG` and `QUARTERMASTER_ACCOUNTS` move these, which the tests use to run in
a temporary folder.

## Packaging

`tools/build_deb.py` builds both packages from the same tree:

- `quartermaster_<version>_all.deb` for the CardputerZero AppStore: the app under `/usr/share/APPLaunch/apps`, with
  the launcher entry and icon, byte-compiled at build time.
- `quartermaster-pi_<version>_all.deb` for a DIY Pi: the app under `/usr/lib/quartermaster/app`, a `quartermaster`
  command that reads the HAT from `/etc/quartermaster/display`, and a systemd unit per user.

Both install the radio helper, its socket, a udev rule and a tmpfiles entry. `tools/build_image.sh` turns the Pi
package into ready-to-flash SD card images. The ESP32 node firmware in `firmware/quartermaster-node` is built with
ESP-IDF, and its binaries ship inside the app so a node can be flashed from the device (`nodes.flasher`). The serial
protocol between app and node is described in [firmware/PROTOCOL.md](../firmware/PROTOCOL.md).

## Testing

The suite runs on two library sets in CI, matching Debian 12 and Debian 13 (the CardputerZero), because Pillow
versions draw text slightly differently.

- **Unit tests** drive each module through injected clocks, launchers and fakes (`tests/fakes.py`), so no test needs
  a radio, a GPS or the network. `tests/conftest.py` points every web address at a closed local port.
- **Screen tests** render every screen and compare it with the committed pictures in `docs/screens`, so a change to
  the UI cannot slip through unnoticed.
- **Packaging tests** build both packages and check them against the AppStore's own install path policy.
- **Documentation tests** check that the README and the guides match the code: version numbers, key names, the
  wording on a DIY Pi.
