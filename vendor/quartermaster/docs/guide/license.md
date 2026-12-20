# License and credits

[Back to the guide](README.md)

## License

Quartermaster is licensed under the GNU General Public License version 3 (GPL-3.0) from version 1.2.2. See [LICENSE](../../LICENSE). Releases before 1.2.2 remain under the MIT License.

In plain words: you may use, share and change Quartermaster. If you share a changed version, you must share its source code under the same license.

Copyright (c) 2026 Valleytech Custom Solutions (Your Pal Kal).

The Inter and JetBrains Mono fonts are included under the SIL Open Font License. Their license files are next to the fonts.

The Quartermaster Node firmware images include ESP-IDF and other open source parts. Their licenses are in [quartermaster/assets/node-firmware-notices.txt](../../quartermaster/assets/node-firmware-notices.txt).

## Credits

Recon and Drive Alerts build on this work and research:

- SquachWatch, created by Talking Sasquach, through [SquachWatch-CYD](https://github.com/skizzophrenic/SquachWatch-CYD) by skizzophrenic, GPL-3.0, at commit `4dba83c0494d789bff952f74b8b39046ff06c3c9`: the detection types with their names and order, how trackers split into Samsung, Google and Tile, fleet camera, dashcam, fleet router and smart speaker address prefixes, hotspot names, AirTag owner and HomePod adverts, evil twin, flood and burst checks, My alerts, and the LoRaWAN frame layout, NetID registry and one-alert-per-operator rule.
- The fleet-router correction follows the false-positive report by stackzac22 and its resolution in SquachWatch-CYD. [Report #167](https://github.com/skizzophrenic/SquachWatch-CYD/issues/167) · [v1.51.1](https://github.com/skizzophrenic/SquachWatch-CYD/releases/tag/v1.51.1)
- The [December 19 passive detection review](detection-review.md) follows SquachWatch-CYD's GPL-3.0 signature table at commit [`8b1a45623939aa0a4f532457c64ce94770f85927`](https://github.com/skizzophrenic/SquachWatch-CYD/blob/8b1a45623939aa0a4f532457c64ce94770f85927/src/signatures.cpp): additional body-video, plate-reader, camera, glasses and drone vendor prefixes, camera-vendor Bluetooth identifiers, and weak wardriver bridge names. The upstream comments credit alpr_detector, Flock-You-Android and OUI Spy for registry research. Quartermaster keeps conservative grades and the exclusions documented in that review.
- [Dragon Detector](https://github.com/valleytechsolutions/dragon-detector) by Valleytech Custom Solutions, MIT: the classifier Recon is ported from, its alert rules, its tone queue, the alerts it sends over USB, and the We-Vibe and Satisfyer services and the `LOVE-` names of its Adult Mode.
- Flock Noir (Your Pal Kal, MIT): Flock facts.
- [flock-you](https://github.com/colonelpanichacks/flock-you) by colonelpanichacks, MIT, with research by NitekryDPaul, DeFlockJoplin and wgreenberg. Deep scan's Flock probe tiers and IE signature come from flock-you, with community research by @NitekryDPaul and DeFlockJoplin. The name of a camera's own access point, `Flock-` and the end of its address, is documented by flock-you and Unified Blue.
- Deep scan's deauth, 5 GHz slice and evil-twin logic are ported from SquachWatch-CYD (GPL-3.0).
- OUI Spy, Unified Blue, Sky Spy and AXEOFF by colonelpanichacks, MIT: body camera research, and the Remote ID element that Parrot drones send.
- [nyanBOX](https://github.com/jbohack/nyanBOX) by jbohack, MIT: AirTag and Find My adverts.
- Fox hunt follows two fox hunts for small radios: [ChimeraBLE](https://github.com/MatthewKuKanich/ChimeraBLE) by Matthew Kukanich, GPL-3.0, whose Geiger-counter beeps come faster and higher as the signal grows, and the Fox Hunt of [POOM](https://github.com/The-POOM/the_poom) by THE POOM, MIT, whose heat levels each have their own beep, and whose readings are smoothed with a median and a moving average and only drop a level 3 dB below the step they climbed. Quartermaster's code is its own; the behavior and the sound follow theirs.
- [ESP32 Marauder](https://github.com/justcallmekoko/ESP32Marauder) by justcallmekoko, MIT: Pwnagotchi and DULT details, the maker ID check of its Flock Sniff for the batteries of Flock cameras, and the Remote ID element that Parrot drones send.
- The device list of [buttplug.io](https://github.com/buttplugio/buttplug), Copyright (c) 2016-2023 Nonpolynomial Labs, LLC, BSD-3-Clause, at commit `179b0d9306f519912c10bdddd111686622b7f63a`: the Bluetooth names, services and maker data of adult devices.
- The Adult Toys app of [Mayhem](https://github.com/portapack-mayhem/mayhem-firmware) for the HackRF PortaPack, GPL-2.0-or-later, and the BLE Spam app of [Momentum](https://github.com/Next-Flip/Momentum-Apps) for the Flipper Zero that it came from: the command advert of LoveSpouse toys.
- "BLE Theft Auto: Evaluating the Security of Aftermarket BLE-based Automotive Remote Control Systems" by researchers at UC San Diego ([paper](https://cseweb.ucsd.edu/~schulman/docs/sec26-bletheftauto.pdf)): the Bluetooth name pattern of KARR Security modules.
- The [Pineapple Pager node for Biscuit](https://github.com/hak5/wifipineapplepager-payloads/pull/396) for the Hak5 Pager by GSHD and [CodeHedge](https://github.com/CodeHedge): what a Pager node says to a Biscuit, which Biscuit node mode follows. The Biscuit Shop logo on the Node tile belongs to [BiscuitShop](https://biscuitshop.us).
- The [ESP32 Dual Band Wardriver](https://github.com/justcallmekoko/ESP32DualBandWardriver) by [justcallmekoko](https://github.com/justcallmekoko), MIT, and the Pager node in his [Hak5 Pager payloads](https://github.com/justcallmekoko/wifipineapplepager-payloads): what an external 6 GHz node says to a Dual Band Wardriver core, which JCMK node mode follows, and how a core shares channels out between its nodes, which Quartermaster's own nodes do too. The JCMK logo on the Node tile belongs to justcallmekoko.
- The Wardrift logo on the Stats pages belongs to [Wardrift](https://wardrift.net). The WiGLE and WDGWars logos, which the Stats pages read from the two sites, belong to [WiGLE](https://wigle.net) and [WDGWars](https://wdgwars.pl).
- The IEEE registration authority (address prefixes), the Bluetooth SIG assigned numbers, the Google Find Hub specification and OpenDroneID (ASTM F3411).

### Thanks

- [justcallmekoko](https://github.com/justcallmekoko)
- [Code_Hedge](https://github.com/CodeHedge)
- Ekoms_Savior
- Jesse Hale
- ChrisDaCrunk
- Vileer from [Hacker Gadgets](https://hackergadgets.com)
- LocoSp
- Awok ([AWOK Dynamics](https://awokdynamics.com))
- [dag nazty](https://github.com/dagnazty)
- Talking Sasquach, creator of SquachWatch

