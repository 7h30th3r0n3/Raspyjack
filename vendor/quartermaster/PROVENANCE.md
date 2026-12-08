# Quartermaster source and rebuild instructions

RaspyJack builds Debian package version `1.4.23~raspyjack1` for CardputerZero and DIY Raspberry Pi. This downstream edition uses the existing 1.4.19 source with the accessory fixes from upstream 1.4.23. Debian upgrades an older bundle to this version and gives the official 1.4.23 release precedence. The application uses the same version string on its About screen.

| Source | Commit |
| --- | --- |
| Original 1.4.19 bundle | [a84d6cb](https://github.com/valleytechsolutions/Quartermaster/tree/a84d6cb2bba707da87be3a82ea63cd022d430a65) |
| 1.4.23 hardware and UI changes | [e41a9bb](https://github.com/valleytechsolutions/Quartermaster/tree/e41a9bb949a4631094a962efc9bcefc09d0f7219) |

The aircraft receiver, LoRa mesh listener, cap driver and wardrive engine match their upstream 1.4.23 Git blobs. The application loop includes the upstream cap checks and accessory notifications. The DIY guide and its two About screenshots come from the same commit and describe the standalone distribution. Both targets keep their existing Recon signal finder. The new standalone Fox hunt mode is omitted from this edition.

The package manifest, runtime version, update comparison and DIY guide link generation account for the downstream version. Node firmware and third-party notices retain their original versions and credits. The packages produced here have downstream contents and hashes. [Official CardputerZero release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/v1.4.23) · [Official DIY release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/pi-v1.4.23)

To build either package on Debian, run the following from the RaspyJack repository. Each command prints the path to its output.

```sh
bash scripts/install_quartermaster.sh --target pi --build-only /tmp/quartermaster-build
bash scripts/install_quartermaster.sh --target cardputer --build-only /tmp/quartermaster-build
```

## Licenses and credits

Quartermaster uses GPL-3.0-only. The upstream package builder records its copyright and includes the project's GPL text and node firmware notices in each Debian package. The font licenses ship beside their fonts. The upstream project's original credits are included here. [GPL text](LICENSE) · [Upstream credits](UPSTREAM-CREDITS.md) · [Font notices](quartermaster/assets/fonts) · [Firmware notices](quartermaster/assets/node-firmware-notices.txt)

Quartermaster Node 1.2.1 images for the ESP32-C3, C5, C6 and S3 ship with their source and build instructions. The node manifest holds the expected sizes, full-image SHA-256 values and application-slice hashes. The upstream notices identify the node license and its ESP-IDF 5.5.6 components. [Node source and build guide](firmware/README.md) · [Image manifest](quartermaster/assets/node/quartermaster-node.json)

The `notices/` directory retains MIT notices for work credited in the source, and the historical Quartermaster MIT notice. The following links identify the copies.

- [ESP32 Dual Band Wardriver](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/b9745dbc15211f99320ae34e63cb174222cf19fa/LICENSE)
- [Dragon Detector](https://github.com/valleytechsolutions/Dragon-Detector/blob/b80165509e2d4b89e09aa2738bf224e118e80819/LICENSE)
- [flock-you](https://github.com/colonelpanichacks/flock-you/blob/1e814bc07ec9cd7c7580fe70b3d16237aa024b37/LICENSE)
- [LORA Tunnel](https://github.com/valleytechsolutions/LORA-Tunnel/blob/c45a40bd9a16e93f052c61ad64ec23849cfe5db7/LICENSE)
- [Quartermaster v1.2.0](https://github.com/valleytechsolutions/Quartermaster/blob/734925790cce9ebd2cacc0799706a751368ec270/LICENSE)
