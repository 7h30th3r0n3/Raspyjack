# Quartermaster source and rebuild instructions

RaspyJack builds Debian package version 1.5.12 for CardputerZero and DIY Raspberry Pi from the exact pinned upstream source below. All 627 imported upstream files retain their Git blobs and file modes. Integration-owned provenance, credits, notices and Git attributes are listed separately in this directory.

An installed official 1.5.12 release and this bundle have the same version, so neither replaces the other. Older packages, including 1.5.11 and the 1.5.12 test candidates, receive an update offer. Declining opens the installed version if its display integration is compatible; newer packages are never downgraded. Both Waveshare profiles require the installed Pi package's display bridge. A failed preflight leaves RaspyJack's LCD and buttons owned by the parent and reports the repair needed.

| Source | Commit |
| --- | --- |
| Quartermaster 1.5.12 | [9590eb4](https://github.com/valleytechsolutions/Quartermaster/tree/9590eb4b8882eea491ea3f10cb1638777fed099b) |

The bundle includes the application, node firmware/source, package builder, packaging files, guides and sample screenshots. Existing wardrive, Recon, standalone Fox hunt, radios, uploads and saved settings remain available. [CardputerZero release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/v1.5.12) · [DIY release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/pi-v1.5.12) · [Upstream changelog](https://github.com/valleytechsolutions/Quartermaster/blob/9590eb4b8882eea491ea3f10cb1638777fed099b/CHANGELOG.md)

## Build the packages

On Debian, run either command from the RaspyJack repository. Each prints its output path and builds without installing:

    bash scripts/install_quartermaster.sh --target pi --build-only /tmp/quartermaster-build
    bash scripts/install_quartermaster.sh --target cardputer --build-only /tmp/quartermaster-build

The vendor snapshot contains the package sources and Scout compiled-profile/equivalence checks. Use the [full pinned upstream checkout](https://github.com/valleytechsolutions/Quartermaster/tree/9590eb4b8882eea491ea3f10cb1638777fed099b) for the complete Python test suite, browser flasher generator and other developer tools referenced by upstream guides; those are not all vendored here.

## Platform scope and acceptance

The launcher hands the screen and controls to the installed app and returns them to RaspyJack on exit. CardputerZero, the Waveshare 1.44inch HAT and Waveshare 1.3inch HAT retain separate platform handling. The documented Quartermaster 1.5.7 CardputerZero setup passed a Scout/GPS recording, save, return to RaspyJack and second-launch check. Those results are not a new 1.5.12 hardware acceptance claim. The two Waveshare hardware handoffs still need physical acceptance. [RaspyJack Scout integration and status](../../docs/scout-cap.md)

Scout Cap is CardputerZero-only. The separate GPIO image uses the seated top connector for C5 data while GPS retains its own UART. First installation or a firmware-family change requires explicit Scout selection and detached USB flashing; ordinary updates retain the detected family. Package installation does not run the opt-in persistent boot setup. The setup helper checks the supported kernel/overlays, preserves the original configuration and offers exact-owned rollback. Factory PINGEQUA firmware remains an identification path, not a Quartermaster scanner. [Scout Cap](docs/Scout-Cap.md) · [GPIO installation and limits](docs/Scout-GPIO-Flow.md) · [Protocol reference](docs/Scout-GPIO-Protocol.md)

The GPIO image passed idle checks, persistent normal-boot setup, repeated app connections, standalone recording with USB adapter removal/reinsertion, and the CardputerZero RaspyJack handoff above. These results cover one tested system's scanner setup, not every accessory combination. The mixed WiGLE rows do not establish Scout-specific row attribution. Recon, wireless-hub traffic and broader loads remain physically unverified. A dedicated hub does not scan locally; GPIO relay observations without bounded upstream timing remain unplaced. The imported upstream guides retain their release-time acceptance statements; the integration guide records later RaspyJack checks.

PALPack, BabelFin and CardConverter V2 apply only to CardputerZero. Rotation applies only to the two Waveshare profiles; HG status additionally requires Raspberry Pi Zero 2 W. These expansion profiles and both DIY images retain their physical acceptance limits. [PALPack](docs/guide/palpack.md) · [HG HAT and rotation](docs/hg-hat.md)

Optional full-channel USB monitoring retains its saved/default choices and does not promise higher network counts. Supported channels depend on the adapter, driver and country. RTL-SDR remains the default aircraft source; HackRF ADS-B remains explicit and experimental. Ordinary CardputerZero alert buffering and volume changes still need speaker acceptance under hardware load.

The 1.5.12 bundle includes the core language catalog and font notices. All non-English packs remain draft; software coverage and rendering checks do not replace fluent-speaker review or physical-display acceptance. [Language guide](docs/guide/languages.md) · [Language font provenance](quartermaster/assets/fonts/LANGUAGE-FONTS.md)

## Integration validation

The 1.5.12 integration passed **47 tests with no skips** on Debian 13 with
Python 3.13.5, Pillow 11.1.0 and NumPy 2.2.4: 29 launcher and Waveshare tests,
12 Scout readiness-helper tests and six shared input-return tests. Both HAT sizes
and flip settings rendered and quit repeatedly using the extracted Pi package's
real renderer with injected peripherals. Changed-Python lint and installer shell
syntax checks passed. [Reproduction and limits](../../docs/scout-cap-internals.md#verification-and-acceptance)
· [Waveshare setup and repair](../../docs/quartermaster-waveshare.md).

Both package targets built and matched independent builds from the pinned upstream
source in control files, installed bytes, permissions, ownership and links. This
includes CardputerZero bytecode: 477 filesystem members and four control members
for CardputerZero, and 357 filesystem members and five control members for Pi.
Archive compression and timestamps were excluded. All 627 imported source files
retain the pinned upstream blobs and modes. The same payload and control contents
and Unix metadata also match the official [CardputerZero 1.5.12](https://github.com/valleytechsolutions/Quartermaster/releases/tag/v1.5.12) and
[Pi 1.5.12](https://github.com/valleytechsolutions/Quartermaster/releases/tag/pi-v1.5.12)
packages, including CardputerZero bytecode. These results do not establish physical Waveshare, Scout,
GPS, RF reception, speaker or remote-service acceptance.

The update coordinates eligible USB and supported-node frequencies in all normal
visit schedules, applies Radio tuning through the same exclusive helper lease,
and preserves a bounded upload batch across service processing and retries.
Auto and Monitor Off remain defaults. Stock scanning, internal connectivity,
GPS, Bluetooth and existing disabled-radio choices retain their roles. Brief
handoff overlap preserves coverage; missing or independent coverage stays visible.
[Channel schedules](docs/guide/channel-priority.md) · [Uploads](docs/guide/uploads.md).

Previously verified Scout sessions can recover after supported interruptions
during recording, with a two-attempt activity budget and the required quiet wait
for uncertain sessions. Existing FLOW2 firmware and GPS transport are retained.
The separate Companion source remains an experimental engineering candidate:
the distributed Python transport does not include the timing-qualified native
runtime and constrained launcher. Its approval and migration tools do not supply
those components or establish package-level GPIO acceptance. Keep a working
FLOW2 installation on FLOW2. [Companion limits](docs/Scout-Companion.md).

## Firmware builds and provenance

Standard ESP32-C3/C5/C6/S3 node images are 1.3.1, built with ESP-IDF 5.5.6. Scout USB is 1.3.1-scout.1; GPIO FLOW is 1.3.2-scout-gpio-exp.3 at 38400 baud. The two Scout recipes use ESP-IDF 5.5.5; the reviewed GPIO recipe additionally pins CMake 4.0.3. [Node build guide](firmware/README.md) · [Standard manifest](quartermaster/assets/node/quartermaster-node.json) · [Scout USB manifest](quartermaster/assets/node/scout/quartermaster-node.json) · [Scout GPIO manifest](quartermaster/assets/node/scout/gpio/quartermaster-node.json)

The GPIO checker establishes build equivalence against the retained hardware-tested image. It distinguishes matching executable/data content from a byte-identical rebuild and reports differences in the permitted diagnostic identity explicitly. It does not replace the bundled runtime BIN or its download checksum. The compressed diagnostic ELF is a build-only fixture outside runtime package assets. [Build-reference policy](firmware/quartermaster-node/reference/README.md)

## Licenses and credits

Quartermaster uses GPL-3.0-only. The package builder includes the GPL text, project copyright, node firmware notices and font licenses. Source attribution is retained, including PINGEQUA hardware/factory-firmware work and its upstream authors; attribution does not imply endorsement. [GPL text](LICENSE) · [Upstream credits](UPSTREAM-CREDITS.md) · [Font notices](quartermaster/assets/fonts) · [Firmware notices](quartermaster/assets/node-firmware-notices.txt)

The existing notices directory retains the historical Quartermaster MIT notice and MIT notices for credited projects:

- [ESP32 Dual Band Wardriver](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/b9745dbc15211f99320ae34e63cb174222cf19fa/LICENSE)
- [Dragon Detector](https://github.com/valleytechsolutions/Dragon-Detector/blob/b80165509e2d4b89e09aa2738bf224e118e80819/LICENSE)
- [flock-you](https://github.com/colonelpanichacks/flock-you/blob/1e814bc07ec9cd7c7580fe70b3d16237aa024b37/LICENSE)
- [LORA Tunnel](https://github.com/valleytechsolutions/LORA-Tunnel/blob/c45a40bd9a16e93f052c61ad64ec23849cfe5db7/LICENSE)
- [Quartermaster v1.2.0](https://github.com/valleytechsolutions/Quartermaster/blob/734925790cce9ebd2cacc0799706a751368ec270/LICENSE)
