# Passive detection review, December 19, 2026

[Back to alerts](alerts.md)

This review compares Quartermaster's existing passive signatures with the public
SquachWatch-CYD source. It does not change how radios scan or request more data
from nearby devices. The added rules classify information already delivered by
ordinary Wi-Fi and Bluetooth discovery. Monitor mode is not required.

## Source reviewed

[TalkingSasquach's GitHub profile](https://github.com/skizzophrenic) owns
[SquachWatch-CYD](https://github.com/skizzophrenic/SquachWatch-CYD), the project linked
by the [official flasher](https://squachwatch.com/). The public branch list at the
time of review had no branch named `dev` or `develop`. The reviewed development
source is `master` at
[`8b1a45623939aa0a4f532457c64ce94770f85927`](https://github.com/skizzophrenic/SquachWatch-CYD/commit/8b1a45623939aa0a4f532457c64ce94770f85927),
dated December 19, 2026, 17:59 UTC. The latest published release at review time
was [v1.55.2](https://github.com/skizzophrenic/SquachWatch-CYD/releases/tag/v1.55.2).
This review makes no claim about private branches or unreleased binaries whose
source is unavailable.

### Follow-up on December 20, 2026

The public `master` branch was checked again at
[`96a573227db0feb85993e1b4617fee2715f9f3f5`](https://github.com/skizzophrenic/SquachWatch-CYD/commit/96a573227db0feb85993e1b4617fee2715f9f3f5).
The [two commits since the reviewed source](https://github.com/skizzophrenic/SquachWatch-CYD/compare/8b1a45623939aa0a4f532457c64ce94770f85927...96a573227db0feb85993e1b4617fee2715f9f3f5)
add Theater playback, display and media-management behavior. They do not change
the signature tables or add a new detection category. The tracker change controls
when an existing following-tracker event interrupts the NEWSROOM presentation;
it is not a new wireless identifier. No additional Quartermaster detection rule
is warranted by this diff. Public branches still include no `dev` or `develop`
branch; this comparison concerns the public `master` source, not private builds.

The relevant additions are in
[`src/signatures.cpp`](https://github.com/skizzophrenic/SquachWatch-CYD/blob/8b1a45623939aa0a4f532457c64ce94770f85927/src/signatures.cpp).
They were introduced by the December 13
[video and plate-reader update](https://github.com/skizzophrenic/SquachWatch-CYD/commit/04d6d513d885c4c43783266eeaf42d4086c16a02)
and [drone, camera and recorder update](https://github.com/skizzophrenic/SquachWatch-CYD/commit/2861242169ba67b810818fc081f86b267b361787).
SquachWatch-CYD is GPL-3.0. Its comments attribute the vendor registry research
to alpr_detector, Flock-You-Android and OUI Spy. See [License and credits](license.md).

All 14 added OUI owners were also checked against the
[Wireshark manufacturer registry](https://www.wireshark.org/download/automated/data/manuf).
The direct IEEE registry endpoint was unavailable during this review. Registry
ownership confirms a maker assignment, not the product using an address. The
[Bluetooth SIG assigned numbers](https://www.bluetooth.com/specifications/assigned-numbers/)
describe the analogous company and member-service assignments.

## Added to the existing categories

| Existing Quartermaster category | Additional evidence | Grade and limit |
| --- | --- | --- |
| Axon body camera | BodyWorn / Utility `00:09:BC`, `00:16:ED`; VIEVU `FC:01:9E`; PRO-VISION `9C:83:BF`; Zepcam `48:46:8D`; Digital Barriers `00:24:39` | Medium vendor evidence. This existing category includes other body and vehicle video makers. The actual maker remains in the detail view. Model, operator and recording state are unverified. |
| ALPR | Carmen / Adaptive Recognition `00:1D:4D`; Redflex `00:30:7E` | Medium vendor evidence. A prefix does not establish a particular plate-reader model or activity. |
| Camera | Dahua `40:12:33`; EZVIZ `08:53:B1`; Insta360 / Arashi Vision `F0:55:82` | Medium vendor evidence; camera, accessory and activity are unverified. |
| Meta glasses | Snap `98:A4:0E` | Medium vendor evidence within the existing camera-glasses category, which already includes Snap. It does not imply Meta ownership or active recording. |
| Drone | Teal Drones `B0:30:C8`; Shield AI `14:DD:48` | Medium vendor evidence. No claim about the operator, purpose, aircraft position or a decoded Remote ID. |
| Camera | Verkada services `FD3A`, `FD3B`, `FC2C`; GoPro services `FEA6`, `FEA5`; Insta360 services `FC2D`, `FC2E`, `FC2F`, `FC30` | Medium camera-vendor evidence. Some identifiers also appear on sensors, door equipment and accessories. |
| Camera | Axis company identifier `0D5B`; Insta360 / Arashi Vision `10D7` | Medium camera-vendor evidence, with model and recording state unknown. |
| Hacker hardware | Bluetooth bridge names `WardriveESP-` or `iosESP-` followed by exactly four hexadecimal digits | Weak, spoofable name hint. It does not pass the usual Medium alert threshold and does not identify hostile activity. Wi-Fi names alone do not use this rule. |

These are additions to existing categories, not new switches. Existing category
selections, confidence thresholds and tones remain in force. A new signature is
not automatically an audible alert when its category is disabled.

OUI rules require a public, globally administered, unicast address. A randomized
Bluetooth address does not become vendor evidence merely because its first three
bytes happen to match. Bluetooth identifiers must occur in properly framed
advertisement fields. Matching bytes inside unrelated payload data do not count.
The new medium camera-vendor identifiers cannot replace an existing more specific
medium or strong classification. Registry membership is evidence of the advertised
identifier, not authentication of the physical device.

GoPro's company identifier, Snap's company/service combination and AirTag's
unpaired advertisement were already supported; they are preserved rather than
presented as new features.

## Deliberately not added

- **General Motorola blocks `10:74:6F` and `9C:86:2B`:** these are also used by
  ordinary radio equipment. Quartermaster retains its existing exclusion instead
  of treating a broad Motorola match as an ALPR device.
- **Atheros factory addresses `00:03:7F:50:00:01` and `00:03:7F:4F:00:16`:** upstream
  associates these with unprovisioned Flock radio images, but reference hardware
  can share them. Quartermaster keeps its existing weak shared-vendor hint and
  does not promote these addresses to medium camera evidence.
- **PLAUD recorders (`9C:06:CF`, company ID `0FB2`):** the current Quartermaster
  listener category is named Smart speakers and is disabled by default. A recorder
  should not silently inherit that label or preference. A separate recorder
  category needs its own user-facing label, translations, preference migration and
  acceptance checks. The upstream comment also says its company-ID match had not
  yet been confirmed over the air.

## Validation limits

Synthetic regression cases cover each new identifier, random and group addresses,
unrelated payload bytes, malformed fields, UUID lookalikes, collisions with existing
signatures, exact name boundaries and weak-name non-alert behavior. Those checks
establish software behavior, not field detection accuracy. Physical observations
are still needed to measure false positives and confirm which products broadcast
each identifier.

No scan cadence, adapter assignment, active connection, GPS path or Scout transport
is changed by these detection additions.
