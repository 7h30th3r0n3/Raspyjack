# Quartermaster source and rebuild instructions

RaspyJack builds Debian package version `1.5.6` for CardputerZero and DIY Raspberry Pi. The bundled upstream files are unmodified, with the same Git blobs and file modes as the source below. An installed official 1.5.6 release and this bundle are the same version, so neither replaces the other. Older releases, including 1.5.5 and 1.5.6 previews, are offered the update.

| Source | Commit |
| --- | --- |
| Quartermaster 1.5.6 | [e2d4b85](https://github.com/valleytechsolutions/Quartermaster/tree/e2d4b850f68b8102b60b3bd97a717c03fd130c89) |

The bundle holds the application, the node firmware source, the packaging files, the Debian package builder, the DIY guide and its screenshots, the package manifest and the license. Earlier bundles left out the standalone Fox hunt mode. This one includes it, with everything else in the release. [Official CardputerZero release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/v1.5.6) · [Official DIY release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/pi-v1.5.6)

To build either package on Debian, run the following from the RaspyJack repository. Each command prints the path to its output.

```sh
bash scripts/install_quartermaster.sh --target pi --build-only /tmp/quartermaster-build
bash scripts/install_quartermaster.sh --target cardputer --build-only /tmp/quartermaster-build
```

The new expansion-board profiles are experimental. PALPack, BabelFin and CardConverter V2 apply only to CardputerZero. Display rotation applies only to the two Waveshare profiles; HG status additionally requires Raspberry Pi Zero 2 W. Physical power, UART, GPS, RTC and display acceptance remains pending. [PALPack](docs/guide/palpack.md) · [HG HAT and rotation](docs/hg-hat.md)

Version 1.5.5 added calibrated CardputerZero alerts, clock recovery, clearer Bluetooth status and optional full-channel USB monitoring. Deep scan remains off by default and saved preferences are retained. All USB monitoring is experimental until physically field-tested; channel availability depends on the adapter, driver and country, and passive monitoring can produce different network counts.

Version 1.5.6 adds AIR/MESH upload controls and receipts, recording recovery, per-node band settings, corrected node identities and experimental HackRF ADS-B reception. RTL-SDR remains the default. Scout Cap is CardputerZero-only: factory GPIO identification and host GPS status require a separately prepared host. The documented one-boot trial is opt-in; package installation does not change boot configuration. Factory GPIO scanning, hub traffic and GPIO flashing are not implemented. The detached Scout USB node image remains experimental. [Scout Cap](docs/Scout-Cap.md) · [GPIO identification trial](docs/Scout-GPIO-Trial.md)

## Licenses and credits

Quartermaster uses GPL-3.0-only. The upstream package builder records its copyright and includes the project's GPL text and node firmware notices in each Debian package. The font licenses ship beside their fonts. The upstream project's original credits are included here. [GPL text](LICENSE) · [Upstream credits](UPSTREAM-CREDITS.md) · [Font notices](quartermaster/assets/fonts) · [Firmware notices](quartermaster/assets/node-firmware-notices.txt)

Quartermaster Node 1.3.1 images for the ESP32-C3, C5, C6 and S3 ship with their source and build instructions. The node manifest holds the expected sizes, full-image SHA-256 values and application-slice hashes. The upstream notices identify the node license and its ESP-IDF components. Standard images use ESP-IDF 5.5.6; the separate Scout 1.3.1-scout.1 image uses ESP-IDF 5.5.5 and remains pending physical acceptance. [Node source and build guide](firmware/README.md) · [Image manifest](quartermaster/assets/node/quartermaster-node.json)

The `notices/` directory retains MIT notices for work credited in the source, and the historical Quartermaster MIT notice. The following links identify the copies.

- [ESP32 Dual Band Wardriver](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/b9745dbc15211f99320ae34e63cb174222cf19fa/LICENSE)
- [Dragon Detector](https://github.com/valleytechsolutions/Dragon-Detector/blob/b80165509e2d4b89e09aa2738bf224e118e80819/LICENSE)
- [flock-you](https://github.com/colonelpanichacks/flock-you/blob/1e814bc07ec9cd7c7580fe70b3d16237aa024b37/LICENSE)
- [LORA Tunnel](https://github.com/valleytechsolutions/LORA-Tunnel/blob/c45a40bd9a16e93f052c61ad64ec23849cfe5db7/LICENSE)
- [Quartermaster v1.2.0](https://github.com/valleytechsolutions/Quartermaster/blob/734925790cce9ebd2cacc0799706a751368ec270/LICENSE)
