# Radio changes in 1.5.3

This release includes the consolidated recording protection, Bluetooth selection, Gh0st wake handling and Waveshare controls alongside the radio changes. Automated tests passed; physical radio exchange, receiver power/recovery and Gh0st/Waveshare behavior still need confirmation on the connected hardware.

## LoRa hardware

| Device | Connection | Messaging |
| --- | --- | --- |
| M5Stack Cap LoRa-1262 | CardputerZero SPI/GPIO | Public Meshtastic and MeshCore channels in supported regions |
| Elecrow MeshStick SX1262 | CH341 USB-to-SPI | Same public messaging; Quartermaster runs the mesh software |
| MeshToad / compatible MeshTadpole | CH341 USB-to-SPI | Same public messaging, with the existing conservative amplified-radio power limits |
| Glytch Mesh Mod | CH341 USB-to-SPI, MeshToad-compatible mapping | Same public messaging; unnamed devices may appear as **LoRa stick** |

These USB radios do not require microcontroller Meshtastic or MeshCore firmware. A serial companion node is a different device and is not added by this update. Other host software, such as `meshtasticd`, must release the USB radio before Quartermaster can open it.

The MeshStick mapping follows [Meshtastic's hardware configuration](https://github.com/meshtastic/firmware/blob/master/bin/config.d/lora-usb-meshstick-1262.yaml). Glytch's [published installer](https://github.com/glytchtech/Pager-Mod-Docs/blob/main/Mesh/payload.sh) selects the MeshToad profile. Quartermaster retains its existing regional and hardware transmit limits, including receive-only operation on Brazil's 923.125 MHz MeshCore channel.

1. Attach an antenna suitable for the selected band. Fit or remove the cap with the CardputerZero powered off.
2. Set your country in Settings. Leave LoRa mesh on Auto or On.
3. Open **Radio > LoRa > Radio device**. **Auto** keeps the original cap-first selection. **LoRa cap only** leaves USB sticks unused. **USB LoRa only** uses a USB radio even with a cap fitted. The cap can continue supplying GPS.
4. If you use USB only and unplug the radio, Quartermaster waits for a USB radio; it does not silently change to the cap. A USB-C data cable or adapter and sufficient USB power are required. The top port still reserves the cap's GPIO pins when a cap is fitted.

## Send and receive a public message

![LoRa menu with Messaging and radio selection](../screens/lora-menu.png)

1. Save and stop any wardrive. Open **Radio > LoRa > Messaging**.
2. Choose **Meshtastic LongFast**, **Meshtastic LongTurbo**, or **MeshCore Public**, where offered for your country. Match the other node's frequency and modem preset. The screen stays on that network for replies.
3. Press **S**, enable sending when asked, choose the network, type a message and press **OK**. On an empty chat, **OK** also opens sending. **Names and power** changes your public display names and transmission power.
4. Incoming public messages appear in the chat. Select one and press **OK** to read it. **Sent** means the radio completed transmission. **Repeated by** means a relay copy was heard; neither confirms that a person read the message.
5. MeshCore requires a valid timestamp. Quartermaster uses GPS time first, then the system clock only when the OS reports that internet time is synchronized. An unset clock produces an explanatory message. Internet access is not required when valid GPS time is available.
6. Leave the screen to release the radio and clear the chat. Messages are not saved or uploaded. **L > All in turn** remains useful for discovery, but can miss messages while listening to another network.

Public channels use publicly known keys and provide no message confidentiality. Private channels, contact pairing, direct messages and delivery receipts are outside this update. During a wardrive the screen only displays what the existing listener hears; sending remains disabled and the normal scan plan is preserved.

## RTL-SDR and HackRF spectrum checks

![Example spectrum results; simulated measurements](../screens/spectrum-results.png)

**Radio > Spectrum** measures relative signal levels across a small preset band. It is not a protocol decoder or a device detector. RTL-SDR Aircraft, Listen, recordings and health checks remain available in their existing locations.

1. Connect an RTL-SDR or HackRF-compatible receiver. With a PortaPack H4M or H4M Pro, select **HackRF USB mode** in its firmware first. A PortaPack's standalone applications are not controlled by Quartermaster.
2. RTL-SDR tools are already a package dependency. HackRF users install the optional host tools once, using their distribution's supported packages:

   ```sh
   sudo apt-get update && sudo apt-get install hackrf
   ```

3. Save and stop collection, and close Aircraft, Listen or LoRa sessions. Open **Radio > Spectrum**, press **OK**, and select the receiver and band.
4. Choose **Scan once**. One receive sweep runs with an eight-second limit. Its strongest bins appear as MHz and relative dB. Values are not calibrated dBm and are not directly comparable between receivers.
5. Close the screen or choose **Stop scan** to cancel. Starting collection asks the existing tool manager to release the receiver first. RF amplification and antenna-port power remain off on HackRF.

HackRF Pro is designed for [compatibility with HackRF One host software](https://greatscottgadgets.com/hackrf/pro/). Actual USB reception, host-tool/firmware compatibility and power stability must still be verified with the connected device. A powered USB hub is advisable when several radios share the CardputerZero supply. Continuous wideband reception is not enabled during wardriving: it can compete for CPU time, USB bandwidth and power needed by GPS and collection.

## Hardware verification

Test the cap, MeshStick and Glytch Mod separately. For each, exchange public messages with a known working peer on both protocols. Check the peer's reception, Quartermaster's reply display, USB removal and reconnection, and switching back to Auto. A simulated radio test cannot establish over-the-air reception or transmission.

With the cap fitted, select USB only and confirm GPS continues updating. Then start a normal wardrive, check Wi-Fi and Bluetooth counts and saved logs, and verify that LoRa sending is blocked. Repeat the recording protection checks from the consolidated candidate. On HackRF and RTL-SDR, confirm that closing Spectrum releases the receiver and that starting a drive stops the tool cleanly. The two DIY display profiles still require their normal physical navigation and launcher-return checks.
