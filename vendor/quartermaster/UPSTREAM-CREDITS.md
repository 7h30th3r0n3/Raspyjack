## Credits

Recon and Drive Alerts build on this work and research:

- SquachWatch, created by Talking Sasquach, through [SquachWatch-CYD](https://github.com/skizzophrenic/SquachWatch-CYD) by skizzophrenic, GPL-3.0, at commit `4dba83c0494d789bff952f74b8b39046ff06c3c9`: the detection types with their names and order, how trackers split into Samsung, Google and Tile, fleet camera, dashcam, fleet router and smart speaker address prefixes, hotspot names, AirTag owner and HomePod adverts, evil twin, flood and burst checks, My alerts, and the LoRaWAN frame layout, NetID registry and one-alert-per-operator rule.
- [Dragon Detector](https://github.com/valleytechsolutions/dragon-detector) by Valleytech Custom Solutions, MIT: the classifier Recon is ported from, its alert rules, its tone queue, the alerts it sends over USB, and the We-Vibe and Satisfyer services and the `LOVE-` names of its Adult Mode.
- Flock Noir (Your Pal Kal, MIT): Flock facts.
- [flock-you](https://github.com/colonelpanichacks/flock-you) by colonelpanichacks, MIT, with research by NitekryDPaul, DeFlockJoplin and wgreenberg. Deep scan's Flock probe tiers and IE signature come from flock-you, with community research by @NitekryDPaul and DeFlockJoplin. The name of a camera's own access point, `Flock-` and the end of its address, is documented by flock-you and Unified Blue.
- Deep scan's deauth, 5 GHz slice and evil-twin logic are ported from SquachWatch-CYD (GPL-3.0).
- OUI Spy, Unified Blue, Sky Spy and AXEOFF by colonelpanichacks, MIT: body camera research, and the Remote ID element that Parrot drones send.
- [nyanBOX](https://github.com/jbohack/nyanBOX) by jbohack, MIT: AirTag and Find My adverts.
- [ESP32 Marauder](https://github.com/justcallmekoko/ESP32Marauder) by justcallmekoko, MIT: Pwnagotchi and DULT details, the maker ID check of its Flock Sniff for the batteries of Flock cameras, and the Remote ID element that Parrot drones send.
- The device list of [buttplug.io](https://github.com/buttplugio/buttplug), Copyright (c) 2016-2023 Nonpolynomial Labs, LLC, BSD-3-Clause, at commit `179b0d9306f519912c10bdddd111686622b7f63a`: the Bluetooth names, services and maker data of adult devices.
- The Adult Toys app of [Mayhem](https://github.com/portapack-mayhem/mayhem-firmware) for the HackRF PortaPack, GPL-2.0-or-later, and the BLE Spam app of [Momentum](https://github.com/Next-Flip/Momentum-Apps) for the Flipper Zero that it came from: the command advert of LoveSpouse toys.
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
- Talking Sasquach, creator of SquachWatch

## Made by Valleytech Solutions

<p align="center">
  <img src="assets/brand/vts-logo-tile.png" width="140" alt="Valleytech Solutions logo">
  &nbsp;&nbsp;&nbsp;
  <img src="assets/brand/bwm-logo-tile.png" width="140" alt="BWM logo">
</p>

<p align="center">
  Quartermaster is made by <a href="https://github.com/valleytechsolutions">Valleytech Solutions</a>.<br>
  The same two logos sail on the ship at start-up and sit on the About screen of the CardputerZero.
</p>

<p align="center">
  <img src="docs/screens/about.png" width="320" alt="The About screen, with the Valleytech Solutions and BWM logos">
</p>
