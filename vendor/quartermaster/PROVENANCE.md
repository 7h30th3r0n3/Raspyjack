# Quartermaster 1.3.1

RaspyJack includes the Quartermaster application developed by Valleytech Custom Solutions (Your Pal Kal). The CardputerZero and DIY Raspberry Pi 1.3.1 release tags point to commit `0b889eac3449cea41da6c3ad2147f5e328ad4c1d`. The integration runs the application under the handheld's login account. [Quartermaster source](https://github.com/valleytechsolutions/Quartermaster/tree/0b889eac3449cea41da6c3ad2147f5e328ad4c1d) · [DIY release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/pi-v1.3.1) · [CardputerZero release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/v1.3.1)

## Package contents

The 148 upstream files occupy 8,450,304 bytes before compression. They include the complete `quartermaster/` runtime, `firmware/` for the external nodes, the application manifest, both targets' Debian build inputs, and the DIY guide and pictures installed by the Pi package. Each of these files matches its Git blob at the pinned commit. The source tree and installed packages have the following relationship.

| Target | Released package | Runtime files | Release package SHA-256 |
| --- | --- | ---: | --- |
| DIY Raspberry Pi | `quartermaster-pi_1.3.1_all.deb` | 71 | `6e907faffe8897bb8a2859d27dd991482fb5495bbc7c63afc596bd058f6f9389` |
| CardputerZero | `quartermaster_1.3.1_all.deb` | 69 | `c4ca5e8089a27bc808c8a60a926ede5de407622383e340e3c592ec6da9a0bd16` |

Every application file in the published packages matches the corresponding source-tree file byte for byte. The upstream CardputerZero packaging omits the two Waveshare display modules. Release hashes identify the published archives. A local build can have different Debian archive timestamps.

To build either package on Debian, run the following from the RaspyJack repository. Each command prints the path to its output.

```sh
bash scripts/install_quartermaster.sh --target pi --build-only /tmp/quartermaster-build
bash scripts/install_quartermaster.sh --target cardputer --build-only /tmp/quartermaster-build
```

## Licenses and credits

Quartermaster 1.3.1 uses GPL-3.0-only. The upstream package builder records its copyright and includes the project's GPL text and node firmware notices in each Debian package. The font licenses ship beside their fonts. The upstream project's original credits are included here. [GPL text](LICENSE) · [Upstream credits](UPSTREAM-CREDITS.md) · [Font notices](quartermaster/assets/fonts) · [Firmware notices](quartermaster/assets/node-firmware-notices.txt)

Quartermaster Node 1.2.0 images for the ESP32-C3, C5, C6 and S3 ship with their source and build instructions. The node manifest holds the expected sizes, full-image SHA-256 values and application-slice hashes. The upstream notices identify the node license and its ESP-IDF 5.5.6 components. [Node source and build guide](firmware/README.md) · [Image manifest](quartermaster/assets/node/quartermaster-node.json) · [Node release commit](https://github.com/valleytechsolutions/Quartermaster/commit/7dd38089b1ccd3f2e564245995d0a5d4e99b109a)

The `notices/` directory retains MIT notices for work credited in the source, and the historical Quartermaster MIT notice. The following links identify the copies.

- [ESP32 Dual Band Wardriver](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/b9745dbc15211f99320ae34e63cb174222cf19fa/LICENSE)
- [Dragon Detector](https://github.com/valleytechsolutions/Dragon-Detector/blob/b80165509e2d4b89e09aa2738bf224e118e80819/LICENSE)
- [flock-you](https://github.com/colonelpanichacks/flock-you/blob/1e814bc07ec9cd7c7580fe70b3d16237aa024b37/LICENSE)
- [LORA Tunnel](https://github.com/valleytechsolutions/LORA-Tunnel/blob/c45a40bd9a16e93f052c61ad64ec23849cfe5db7/LICENSE)
- [Quartermaster v1.2.0](https://github.com/valleytechsolutions/Quartermaster/blob/734925790cce9ebd2cacc0799706a751368ec270/LICENSE)
