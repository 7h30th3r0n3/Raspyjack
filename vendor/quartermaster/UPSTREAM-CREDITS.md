## Credits

Quartermaster builds on this work and research:

- SquachWatch, created by Talking Sasquach, through [SquachWatch-CYD](https://github.com/skizzophrenic/SquachWatch-CYD) by skizzophrenic, GPL-3.0, at commit `b90ea77a3f057604a2d4b11c9384bb28a00c57df`: the detection types with their names and order, how trackers split into Samsung, Google and Tile, the camera, body camera, ALPR, doorbell, drone, glasses, fleet camera, dashcam, fleet router and smart speaker address prefixes with their registry grades, camera maker IDs, the grades of each signature, the Wi-Fi client look-up of Deep scan, hotspot names, AirTag owner and HomePod adverts, evil twin, flood and burst checks, My alerts, and the LoRaWAN frame layout, NetID registry and one-alert-per-operator rule.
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
- [PINGEQUA Lab](https://www.pingequa.com/products/cardputer-adv-scout-cap) created the Scout Cap hardware and its [factory firmware adaptations](https://github.com/pingequalab/scout-cap-firmware). That firmware builds on 7h30th3r0n3's Evil-M5Project ESP32-C5 companion firmware, with both authors credited under its [MIT license](https://github.com/pingequalab/scout-cap-firmware/blob/main/LICENSE). Quartermaster maintains the experimental CardputerZero adaptation described in the [Scout Cap guide](docs/Scout-Cap.md).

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
- [PINGEQUA Lab](https://www.pingequa.com)

## Made by Valleytech Solutions

<p align="center">
  <img src="https://raw.githubusercontent.com/valleytechsolutions/Quartermaster/9590eb4b8882eea491ea3f10cb1638777fed099b/assets/brand/vts-logo-tile.png" width="140" alt="Valleytech Solutions logo">
  &nbsp;&nbsp;&nbsp;
  <img src="https://raw.githubusercontent.com/valleytechsolutions/Quartermaster/9590eb4b8882eea491ea3f10cb1638777fed099b/assets/brand/bwm-logo-tile.png" width="140" alt="BWM logo">
</p>

<p align="center">
  Quartermaster is made by <a href="https://github.com/valleytechsolutions">Valleytech Solutions</a>.<br>
  The same two logos sail on the ship at start-up and sit on the About screen of the CardputerZero.
</p>

<p align="center">
  <img src="docs/screens/about.png" width="320" alt="The About screen, with the Valleytech Solutions and BWM logos">
</p>

## License

Quartermaster is licensed under the GNU General Public License version 3 (GPL-3.0) from version 1.2.2. See [LICENSE](LICENSE). Releases before 1.2.2 remain under the MIT License.

Copyright (c) 2026 Valleytech Custom Solutions (Your Pal Kal).

The Inter and JetBrains Mono fonts and the Noto-derived Quartermaster UI script fonts are included under the SIL Open Font License. Their copyright and license notices are retained next to the fonts. [Script font sources and modifications](quartermaster/assets/fonts/LANGUAGE-FONTS.md).

The Quartermaster Node firmware images include ESP-IDF and other open source parts. Their licenses are in [quartermaster/assets/node-firmware-notices.txt](quartermaster/assets/node-firmware-notices.txt).
