# The wardrive screen and keys

[Back to the guide](README.md)

## Moving around

| Key | What it does |
| --- | --- |
| **F X Z C** or the arrow keys | Up, down, left, right (F, X, Z and C have arrows printed on them) |
| **OK** (Enter) | Open or confirm |
| **Esc** | Back |
| **Space** | On the menu: start or stop a wardrive |
| **W R L A H S T N** | On the menu: jump to Wardrive, Recon, Logs, Radio, Hardware, Settings, Stats or Node |
| **Esc** or **Q** on the menu | Quit Quartermaster. It asks first, with **Cancel** picked: move to **Quit** with **Z** or **C** and press **OK**, or press **Y** |

In a text box (for example when you type a key):

| Key | What it does |
| --- | --- |
| **Sym**, then a key | Types the symbol printed on that key |
| **Tab** | Opens a list of every symbol to pick from |
| **Del** | Erases |
| **OK** | Saves |
| **Esc** | Cancels |

## The wardrive screen

Start a wardrive with **W** or **Space** on the menu.

At the top are three counters:

- **WI-FI**: Wi-Fi networks heard.
- **BLUETOOTH**: Bluetooth devices heard.
- **LOGGED**: rows written to the log.

Under them:

- **2.4 GHz, 5 GHz, 6 GHz** with a number each: networks per band.
- **!3** (for example): alerts on this drive. Red when one of them is urgent. See [Drive Alerts](alerts.md).
- **Q 9m** (for example): alerts are quiet for 9 more minutes.
- **DEEP**: [Deep scan](deep-scan.md) is listening. **DEEPx3** means three adapters listen. **F2** means it heard Flock frames twice. This counts sightings, not cameras, so one camera can raise it several times.
- On the right: how many radios and nodes scan, and, when you have them, the number of aircraft and mesh nodes.

Below that, one line in amber or red appears when something needs your attention, such as "GPS fix lost. Logging pauses until it is back." See [Troubleshooting](troubleshooting.md).

The list at the bottom shows the newest devices heard. For Wi-Fi each row shows the band, the name, the security, the channel and the signal strength. Bluetooth rows show **BT**. Networks on your ignore list show **IGNORED** and are never written to the log.

### Hidden networks and remembered names

A hidden network has not supplied a usable name in that observation. Quartermaster can still identify its access point by its BSSID, the Wi-Fi address. **Hidden 01:23:45**, for example, uses the last three pairs of that address so unnamed entries are easier to tell apart. This suffix is a short display aid, not a unique identity; tracking always uses the full address. Band, channel, security and signal remain available. Small DIY screens show the details that fit their layout.

When Quartermaster hears a name for the same access point during a drive, it updates the existing entry. A later blank reading does not erase that name or create another unique network just because the name changed. Recon now retains names heard within its session in the same way. Actual newly received names replace older ones.

**Previously: Example name** means the local history remembers that name for the exact access point, but the current entry has not confirmed it. The hint can come from an earlier drive, another mode or an entry released from memory during a long session. Recon's device details show **Previously seen as** and explain that distinction alongside the full address and radio details. An access point can be renamed, replaced or imitate another address, so a remembered name is a hint rather than proof of its present name or owner. Manufacturer evidence, where Recon already provides it, is separate from the network name.

Historical hints are for the screen. They do not fill the current recording's SSID, alter unique-network counts or supply evidence to alert classifications. Names actually heard during the current drive still follow the existing saved-log behavior. Quartermaster cannot discover a never-observed name from the address alone.

To inspect an unnamed device in Recon on CardputerZero, press **A** to show all devices, select its row and press **OK**. On a DIY screen, hold **K3**, choose **All**, then open the device. The detail view can be scrolled to read the full address and radio information.

Name history works with **Monitor mode Off**. It uses observations already delivered by the existing scanners and nodes; it adds no connection attempt, scan request or channel change. The cache learns from this version onward and does not scan old recording files. See [Files and logs](files.md#remembered-wi-fi-names) for storage, retention and removal.

## Keys on the wardrive screen

| Key | What it does |
| --- | --- |
| **OK** or **S** | Stop the wardrive. It asks first. Press **OK** again to stop and save. Or choose **Stop, don't save**. |
| **Tab** (or **Z** / **C**) | Show Wi-Fi and Bluetooth, only Wi-Fi, or only Bluetooth |
| **A** | The alerts of this wardrive (when Drive Alerts are on) |
| **Q** | No alert tones or banners for 10 minutes. Press again to end it |
| **Del** | Hide the alert banner on screen. With no banner showing, Del goes back like Esc |
| **Esc** | Back to the menu. The wardrive keeps running. Press **W** to come back to it |

While the wardrive waits for a GPS fix, **OK** shows "Stop" instead of "Stop + save", because there is nothing to save yet.

Settings in the Scanning, Deep scan, Logging and GPS sections cannot be changed during a wardrive. Settings says "Stop the wardrive to change this setting." While Recon runs, the Deep scan settings are locked the same way, with "Stop Recon to change this setting." All other settings, such as Drive Alerts, change at once.

Recon and a wardrive never run together. If you start one while the other runs, Quartermaster asks first and stops the other.

On Gh0st OS, an active wardrive keeps the foreground app awake so the automatic screen timeout does not pause scanning or GPS. The normal timeout resumes after the drive stops. The OS's app switch and manual lock still work.

Bluetooth radio in Settings can use Auto, USB only, or Built-in only. Auto keeps the existing BlueZ controller choice. USB only waits for a USB Bluetooth dongle and resumes after one is plugged in; an ESP32 node keeps scanning through its separate connection. The choice also applies in Recon.

## Plugging in and pulling out during a wardrive

You can plug in or pull out a device while a wardrive runs. The wardrive keeps going, and a short notice says what changed:

| Device | Pulled out | Plugged back in |
| --- | --- | --- |
| A USB Wi-Fi adapter | "MT7921AU adapter removed." Its channels go to the adapters that are left. | "MT7921AU adapter plugged in." It scans within a few seconds. |
| The GPS | "GPS lost. Rows wait for a fix." | "GPS found." Any GPS that is plugged in is used. |
| The RTL-SDR stick | "RTL-SDR stick removed. Aircraft paused." | "RTL-SDR stick plugged in." Aircraft are heard again within about 5 seconds. |
| The Cap LoRa-1262 | "LoRa cap removed. LoRa paused." | "LoRa cap found. Mesh nodes are logged." LoRa listens again within about 5 seconds. |

The notice names the adapter by its chip, as the Hardware screen does. When several devices change at once, such as a USB hub pulled out, the notice says "3 devices changed. See Hardware." Nodes say when they are plugged in, as [Nodes](nodes.md) explains. What a device heard before it was pulled out stays in the wardrive. M5Stack does not make its caps for plugging in while switched on, so fit the cap with the Cardputer off when you can.

## Stopping without saving

For a test drive you do not want to keep, the stop question has three choices: **Cancel**, **Stop + save** and **Stop, don't save**. "Stop + save" is the one selected, so pressing **OK** twice always saves.

1. Press **OK** on the wardrive screen.
2. Press **C** (or move right) to **Stop, don't save**, then **OK**.
3. It asks "Throw away this wardrive?" and says how many networks will be lost. Choose **Throw away** and press **OK**.

That wardrive's log, summary, aircraft, mesh and alert files are removed from the device, and nothing more of it is uploaded. Files from earlier wardrives are not touched. This cannot be undone.

On a very long drive the log is split into parts of 8 MB, and a finished part may be uploaded while you still drive. Such a part stays on the upload site. The question then says "Parts already uploaded stay on the upload sites", and the notice after it says "Uploaded parts stay on the sites."

If a file could not be removed, the notice says "Some files of this wardrive could not be removed". What stays can come back as a log the next time Quartermaster starts. Delete it then on the Logs screen.

On a DIY Raspberry Pi, the stop question looks different. See [Stopping on a Pi](#stopping-on-a-pi).

## Recording warnings

During a wardrive, these notices can appear even when you are on a different screen. They leave the controls available. **Settings > System alerts** lets you change the sounds independently of Drive Alerts. Visual warnings stay on.

| Message | What it means |
| --- | --- |
| LOW STORAGE | Less than 128 MiB is available where the logs are saved. The drive continues. Free space before the card fills. The warning resets when there is at least 160 MiB free or a new drive starts. |
| READ-ONLY STORAGE | The system reports a read-only log volume. New records may not be saved. |
| STORAGE FULL | A write failed because the volume is full or the account reached its storage limit. |
| LOG WRITE FAILED | Part of the log or a companion file could not be saved. Check the summary when you stop. Even if writing resumes, earlier records may be missing. |
| GPS FIX LOST | After the first fix, the GPS has gone 15 seconds without a position good enough to log. Give the receiver a clear view of the sky. |
| GPS FIX RESTORED | Usable positions have returned for 3 seconds. Recording can resume as soon as a fix is usable, even before this message appears. |

**Storage sounds** starts on. **GPS fix sounds** starts off. The initial wait for GPS and brief drops are quiet. The CardputerZero's 5 % battery alarm takes priority and remains independent of both settings.

## Low battery

At 5 % battery or below off the charger, the CardputerZero sounds an alarm, shows a warning and immediately saves and stops the wardrive. A DIY Pi with a battery gauge keeps recording and saves more often. See [Battery](first-start.md#battery).

## When you stop

The summary shows the numbers of the drive and the file it was saved as. It also says what happens next, for example "Uploading to WiGLE, WDGWars." or "Press K to add your upload keys."

| Key | What it does |
| --- | --- |
| **L** | Logs |
| **U** | Upload now |
| **K** | Keys |
| **W** | Start a new wardrive |
| **Esc** or **OK** | Back to the menu |

If Drive Alerts found something, a short note lists the alerts of the drive.

## Logs screen

Each saved log shows its date and size, and one dot per upload site (WiGLE, WDG, DRIFT):

- green dot: sent,
- amber ring: waiting to be sent,
- red dot: refused (open the log to see why),
- dash: this file is not for that site (aircraft and mesh files never go to WiGLE),
- thin empty ring: no key saved for that site.

**AIR** marks an aircraft file, **MESH** a mesh file, **REC** the log being written now.

The line over the list says how the uploads stand, such as "Every log has been sent" or "2 uploads waiting". See [Uploads](uploads.md#uploads-on-the-logs-screen).

Keys: **OK** opens a log, **U** uploads now, **S** opens the upload sites. In a log: **R** opens its report, **U** sends it again, **D** deletes it.

### The report of a log

Open a wardrive log and press **R**. Quartermaster reads the log once and shows what the drive found on five pages. **Z** and **C**, or the left and right arrows, go through them.

| Page | What it shows |
| --- | --- |
| Overview | A grade from **A** to **F** for the Wi-Fi security you drove past, with its score out of 100, and the Wi-Fi networks, Bluetooth devices, distance and time of the drive. |
| Security | How many networks are Open, WEP, WPA, WPA2, WPA2/WPA3, WPA3, Enhanced Open and Enterprise, and how many have WPS on, offer only TKIP or hide their name. |
| Signal | The networks on 2.4, 5 and 6 GHz with the busiest channels of each, and the best signal of each network in steps of 10 dBm. |
| Drive | When the drive started, how long and how far it went, the average and top speed, and how many devices it found per km and per minute. |
| Findings | What stands out, in plain sentences, the most important first. |

The grade is the average of what each network's security is worth: an open network 0, WEP 5, WPA 25, WPA2 70, WPA2/WPA3 88 and WPA3 or Enterprise 100. A network with WPS on loses 10, and one that offers only TKIP loses 15. The grade and the counts match the Analyze page of Quartermaster Desktop.

Each device counts once, however often it was heard. The distance and the speeds come from the GPS positions in the log. A jump of the GPS and the time you stood still are left out, so a stop of a minute or more is not moving time, and the top speed is taken over stretches of 5 seconds. Desktop counts a long stop as moving time, so its average speed can be lower for the same log.

The report is read only while no wardrive and no Recon runs, so that it never slows a scan. During one, it says "The scan comes first". The log that is being written has no report yet: it says "Still recording". Aircraft and mesh files have no report.

## Starting a wardrive by itself

Set **Settings > Start wardrive on launch** to **Yes** and Quartermaster skips the menu and starts scanning when it opens.

## On a DIY Raspberry Pi

### The keys on a Pi

| On the CardputerZero | On a DIY Raspberry Pi |
| --- | --- |
| **F X Z C** or the arrow keys | Move the joystick |
| **OK** (Enter) | Press the joystick, or press **K1** |
| **Esc** | **K2** |
| A letter key, **Space**, **Tab** or **Del** | Hold **K3** and choose from the list |

Tap **K3** for Home. Hold **K3** for 0.6 seconds to open a list of the actions of the screen you are on, which the CardputerZero has on letter keys. While an alert shows, the list also has **Dismiss alert**, and during a wardrive **Quiet 10 min**. On most screens it ends with **Pan details** (see below). Move to an action and press **OK**. **K2** closes the list.

A USB keyboard works on the Pi too, with the same keys as on the CardputerZero. **Tab** and the keys for up and down work differently, to match the HAT. **Tab** does the same as holding **K3**. Up and down, on the arrow keys or on **F** and **X**, do what the joystick does: on the menu they move one item at a time, and in a question, such as "Stop the wardrive?", they show more of the text. There, only left and right change the choice. Plug the keyboard in before you switch the Pi on, because Quartermaster looks for a keyboard only when it starts.

### What fits on the small screen

The screens you use most have their own layout for the small square screen: the menu, the wardrive screen, the stop question, Hardware, Settings, Logs, Keys, Stats, the phone setup, text boxes and the aircraft viewer, among others. Other screens, such as the upload sites, Recon and the alert list, show the CardputerZero screen at its real size, so only a part of it fits. On those screens the joystick moves through the list as usual. To see the rest, hold **K3** and choose **Pan details**. Then move the joystick to look across the screen, and press **K2** when you are done.

### The menu on a Pi

Both Waveshare displays use a compact list with a highlighted selection. Up and down move one item; left and right move a page. The list stops at its first and last items, with the selected row kept visible. All eight menu actions remain available.

Choose **Wardrive** and press **OK** to start a wardrive. **K3** on the menu offers **Start wardrive**, and **Stop wardrive** while one runs.

**K2** on the menu asks "Quit Quartermaster?", with **Cancel** picked. If you move to **Quit** and press **OK**, Quartermaster closes. It stays closed until the Pi starts again.

### The wardrive screen on a Pi

At the top are the timer and **GPS fix** or **No fix**. Under them are three counts: **Wi-Fi**, **Bluetooth** and **Total found**, which is the sum of the first two. These are tracked devices, not log rows. Aircraft, mesh and scanner-node status remain separate. LoRa-only recordings show **Mesh nodes** and **Packets heard** instead. Alerts and recording warnings remain visible. The main view omits the recent-network ticker and band counts; hold **K3** and choose **Pan details** for the detailed layout and its recent-device list.

| On a DIY Raspberry Pi | What it does |
| --- | --- |
| **OK** | Stop the wardrive. It asks first. |
| Joystick left or right, or **K3** and then **Filter** | Filter the recent list in **Pan details** to Wi-Fi and Bluetooth, only Wi-Fi, or only Bluetooth. The main totals and collection settings do not change. |
| **K3**, then **Alerts** | The alerts of this wardrive (when Drive Alerts are on) |
| **K3**, then **End quiet** | End a quiet time early |
| **K3**, then **Dismiss alert** or **Quiet 10 min** | Only while an alert shows. See [Drive Alerts](alerts.md#on-a-diy-raspberry-pi). |
| **K2** | Back to the menu. The wardrive keeps running. Choose **Wardrive** again to come back to it. |

The pictures show a wardrive and its **K3** list. The 1.44inch HAT is drawn at twice its size.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/wardrive.png" width="256" alt="A wardrive on the 1.44inch HAT: timer, GPS fix, Wi-Fi, Bluetooth and combined total"> | <img src="../screens/diy/240/wardrive.png" width="240" alt="A wardrive on the 1.3inch HAT: timer, GPS fix, Wi-Fi, Bluetooth and combined total"> |
| <img src="../screens/diy/128/actions.png" width="256" alt="The K3 list during a wardrive on the 1.44inch HAT: Filter, Alerts and Pan details"> | <img src="../screens/diy/240/actions.png" width="240" alt="The K3 list during a wardrive on the 1.3inch HAT: Filter, Alerts and Pan details"> |

### Stopping on a Pi

The stop question shows one choice at a time, with what that choice does. **Stop + save** comes first, so **OK** again saves the drive. Move the joystick right for **Stop, don't save**, and left for **Cancel**. When the text is long, move the joystick up and down to read all of it.

**Stop, don't save** asks once more, with **Cancel** picked. Move right to **Throw away** and press **OK**.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/stop.png" width="256" alt="The stop question on the 1.44inch HAT, with Stop + save picked"> | <img src="../screens/diy/240/stop.png" width="240" alt="The stop question on the 1.3inch HAT, with Stop + save picked"> |
| <img src="../screens/diy/128/stop-no-save.png" width="256" alt="The stop question on the 1.44inch HAT, with Stop, don't save picked"> | <img src="../screens/diy/240/stop-no-save.png" width="240" alt="The stop question on the 1.3inch HAT, with Stop, don't save picked"> |

### Typing in a text box on a Pi

Hold **K3** to open a keyboard on the screen. Move to a character with the joystick, and press **OK** to type it. **⌫** erases a character and **✓** saves. **K2** closes the keyboard. With the keyboard closed, **OK** saves and **K2** cancels. A USB keyboard types straight into the box.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/keyboard.png" width="256" alt="The keyboard on the screen of the 1.44inch HAT, with a key being typed that shows as dots"> | <img src="../screens/diy/240/keyboard.png" width="240" alt="The keyboard on the screen of the 1.3inch HAT, with a key being typed that shows as dots"> |

### The summary and the Logs screen on a Pi

The summary shows every number and where the log went. Move the joystick up or down to scroll. **K3** offers **Logs**, **Upload now** and **New wardrive**. **OK** or **K2** goes back to the menu. When no upload keys are saved, the summary says "Add your upload keys under Settings > Keys." When **Settings > Send logs** is on **Only when asked**, it says "Automatic uploads are off. Hold K3 and choose Upload now."

The Logs screen lists your logs by date. The line under the list shows the size of the log you are on, with **REC** for the log being written now, **AIR** or **MESH** for aircraft and mesh files, and **refused** or **waiting** when a site refused it or has not got it yet. **K3** offers **Upload now** and **Sites** (the upload sites). The dot for each site is only on the CardputerZero layout: hold **K3** and choose **Pan details**. **OK** opens a log, and there **K3** offers **Report** (wardrive logs only), **Upload again** and **Delete**. On the small screen the report is one list: move the joystick up or down to scroll it.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/logs.png" width="256" alt="The Logs screen on the 1.44inch HAT: saved logs by date, and the size of the one picked"> | <img src="../screens/diy/240/logs.png" width="240" alt="The Logs screen on the 1.3inch HAT: saved logs by date, and the size of the one picked"> |
