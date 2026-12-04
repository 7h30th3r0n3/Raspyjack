# Quartermaster 1.4.19

RaspyJack includes the Quartermaster application developed by Valleytech Custom Solutions (Your Pal Kal). The CardputerZero and DIY Raspberry Pi 1.4.19 release tags point to commit `a84d6cb2bba707da87be3a82ea63cd022d430a65`. The integration runs the application under the handheld's login account. [Quartermaster source](https://github.com/valleytechsolutions/Quartermaster/tree/a84d6cb2bba707da87be3a82ea63cd022d430a65) · [DIY release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/pi-v1.4.19) · [CardputerZero release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/v1.4.19)

## Package contents

The 222 upstream files occupy 9,146,339 bytes before compression. They include the complete `quartermaster/` runtime, `firmware/` for the external nodes, the application manifest, both targets' Debian build inputs, and the DIY guide and pictures installed by the Pi package. Each of these files matches its Git blob at the pinned commit. The source tree and installed packages have the following relationship.

| Target | Released package | Source and asset files | Release package SHA-256 |
| --- | --- | ---: | --- |
| DIY Raspberry Pi | `quartermaster-pi_1.4.19_all.deb` | 99 | `d036df2c2dc908c3b31dbf3f843f91ba224302a4e243dc8990459316c9a2719c` |
| CardputerZero | `quartermaster_1.4.19_all.deb` | 97 | `6382ba11a1707bee12cc5917279729199d7a9408f75e4ad1790e1bec9af7711a` |

The application source files and assets in both packages match the pinned tree. The CardputerZero build omits the two Waveshare display modules and includes compiled Python bytecode. Release hashes identify the published archives. A local build can have different Debian archive timestamps.

To build either package on Debian, run the following from the RaspyJack repository. Each command prints the path to its output.

```sh
bash scripts/install_quartermaster.sh --target pi --build-only /tmp/quartermaster-build
bash scripts/install_quartermaster.sh --target cardputer --build-only /tmp/quartermaster-build
```

## Licenses and credits

Quartermaster 1.4.19 uses GPL-3.0-only. The upstream package builder records its copyright and includes the project's GPL text and node firmware notices in each Debian package. The font licenses ship beside their fonts. The upstream project's original credits are included here. [GPL text](LICENSE) · [Upstream credits](UPSTREAM-CREDITS.md) · [Font notices](quartermaster/assets/fonts) · [Firmware notices](quartermaster/assets/node-firmware-notices.txt)

Quartermaster Node 1.2.1 images for the ESP32-C3, C5, C6 and S3 ship with their source and build instructions. The node manifest holds the expected sizes, full-image SHA-256 values and application-slice hashes. The upstream notices identify the node license and its ESP-IDF 5.5.6 components. [Node source and build guide](firmware/README.md) · [Image manifest](quartermaster/assets/node/quartermaster-node.json)

The `notices/` directory retains MIT notices for work credited in the source, and the historical Quartermaster MIT notice. The following links identify the copies.

- [ESP32 Dual Band Wardriver](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/b9745dbc15211f99320ae34e63cb174222cf19fa/LICENSE)
- [Dragon Detector](https://github.com/valleytechsolutions/Dragon-Detector/blob/b80165509e2d4b89e09aa2738bf224e118e80819/LICENSE)
- [flock-you](https://github.com/colonelpanichacks/flock-you/blob/1e814bc07ec9cd7c7580fe70b3d16237aa024b37/LICENSE)
- [LORA Tunnel](https://github.com/valleytechsolutions/LORA-Tunnel/blob/c45a40bd9a16e93f052c61ad64ec23849cfe5db7/LICENSE)
- [Quartermaster v1.2.0](https://github.com/valleytechsolutions/Quartermaster/blob/734925790cce9ebd2cacc0799706a751368ec270/LICENSE)
