# Uploads

[Back to the guide](README.md)

Quartermaster can send your logs to three sites by itself: **WiGLE**, **WDGWars** and **Wardrift**. Use any one of them, or all three.

| What | WiGLE | WDGWars | Wardrift |
| --- | --- | --- | --- |
| Wi-Fi and Bluetooth logs | Yes | Yes | Yes |
| Aircraft | No | Yes | Yes |
| Mesh nodes | No | Yes | Yes |

## Find aircraft and mesh uploads

Quartermaster **1.5.6** adds direct links to saved radio logs on CardputerZero and the Waveshare DIY profiles.

1. Record a normal wardrive or a LoRa-only wardrive. Wait for a usable GPS fix and decoded aircraft or mesh nodes, then choose **Stop + save**.
2. Open **Logs** and press **Tab** to cycle **All**, **Wi-Fi / BT**, **Aircraft** and **Mesh**. On Waveshare DIY, choose **Type** from the K3 actions menu.
3. From the aircraft list or **Local Captures**, **U** opens the saved **Aircraft logs**. Local Captures holds separate track/frame files; opening uploads does not convert or send those raw captures.
4. In **Radio > LoRa**, choose **Saved mesh logs**. **U** also opens them from the live nodes, chat or packet screen.
5. For every eligible saved recording, return to the **All** list and choose **Upload all saved** (**U**). To send only one file, highlight it in a filtered list or open its details, then choose **Upload this log**. Aircraft and mesh require a WDGWars or Wardrift key; a WiGLE key does not enable those destinations.

If the filtered list is empty, viewing aircraft or decoded packets alone is not enough. A wardrive must have recorded data after its first usable GPS fix and finished saving. Check the saved-drive summary and any storage warning. AIR/MESH files can exist without a Wi-Fi CSV, and are retained after uploading.

Mesh uploads contain identified node observations, not chat text or arbitrary raw packets. **WDGWars needs the node's own advertised position**; the receiver's GPS is not substituted. Wardrift can receive valid node identities without an advertised position. LoRaWAN/operator detections are separate alerts, not mesh-node uploads.

An accepted receipt confirms delivery to the service, not points. Wardrift mesh results distinguish confirmed nodes from accepted telemetry reports: discovery-only uploads can correctly show zero reports. Aircraft receipts distinguish accepted records from credited aircraft; a confirmed upload can earn zero new credits. Empty or malformed successful HTTP replies remain unconfirmed and retry; explicit refusals remain visible. Check the site's corresponding records when validating a fresh upload.

When WDGWars queues an import, its job ID stays with the saved log. **One Upload press is enough to follow that accepted job:** Quartermaster checks its status automatically, including with **Only when asked** selected and after reopening the app. The saved manual batch also continues with its other authorized files. A status check does not grant permission for any additional file outside that batch. A queued aircraft batch can finish and continue the remaining batches of that same file. Quartermaster keeps the job ID while processing is unconfirmed and checks it instead of resending queued data.

Healthy queued-job checks start after 5 seconds, then wait 10, 20, 30 and at most 60 seconds between checks. Multiple pending jobs make progress within bounded worker passes; a long-running job does not prevent another from completing. Connection failures, or a failure at another service in the same pass, use the longer retry schedule below. With **Only when asked**, checks pause after 30 attempts per job if processing is still unconfirmed; **Upload** resumes checks of the same job. A refused key pauses them until the key is repaired. Completed processing and import failures are reported separately; completed processing can still import zero new records. Original files remain on the device.

WDGWars mesh receipts must account for the whole submitted batch before Quartermaster advances to the next batch. An incomplete or inconsistent count stays pending. All-zero counters without an explicit error or duplicate message also remain unconfirmed: a zero rejected count does not mean every node was refused. The server provides aggregate counts, so Quartermaster cannot identify individual unconfirmed rows; a later attempt retries that unresolved batch while preserving every earlier confirmed batch. If the counts exceed the batch size, Quartermaster also leaves the receipt unconfirmed: it cannot safely infer which counters overlap. This can leave a server-processed batch pending until a usable receipt or explicit duplicate confirmation arrives; check the website if it persists. Explicit whole-batch duplicate receipts remain accepted. Merged nodes are shown separately from new nodes.

Aircraft use WDGWars' signed aircraft API and Wardrift's aircraft gzip format. WDGWars receives the aircraft's own position and recorded observation time, never the receiver's location or the time the upload was sent. Aircraft without a usable position/time cannot be submitted to that service. A partial receipt shows how many records remain unconfirmed; it does not mark the whole file as delivered.

## Getting your keys

Each site gives you a key on its own website. Uploads never need your password. Only [Stats](stats.md) asks for one, once, to sign in to your Wardrift account. The password is never saved.

| Site | Where to find the key |
| --- | --- |
| [WiGLE](https://wigle.net) | Account page, then **Show My Token**. You need both the **API Name** and the **API Token**. On the phone page you can paste the "Encoded for use" line instead. |
| [WDGWars](https://wdgwars.pl) | Profile, then **Generate API key**. |
| [Wardrift](https://wardrift.net) | Dashboard, then **API Keys**. Create a key for a wardriving device. |

## Where Keys is

**Keys** is in **Settings**, the line above **About**. From the menu, press **S**, then move up twice with **F**. The list goes round to its end, so the second step lands on **Keys**. Press **OK**. The line shows how many of the 3 sites have a key, such as "2 of 3 set".

<p align="center">
  <img src="../screens/settings-keys.png" width="320" alt="The end of Settings: Check for updates, then Keys with 2 of 3 set, then About">
</p>

Two screens have a shortcut. **K** opens Keys from the summary of a wardrive and from the upload sites of Logs.

In versions before 1.4.17, Keys is a tile on the menu, with the key **K**. Its place on the menu now belongs to [Stats](stats.md).

## Entering keys from your phone or computer (easiest)

1. Join the Cardputer to Wi-Fi in the CardputerZero settings. Your phone or computer must be on the **same** Wi-Fi.
2. Open **Settings > Keys**, then press **OK** on the first row, "Set up from a phone or PC".
3. Scan the QR code with your phone. The link in the code already holds the PIN, so the page fills it in by itself.
4. Or type the address on the screen into a browser. Then enter the 6-digit PIN shown on the Cardputer.
5. Paste your keys and press **Save keys**. The Cardputer says "Keys saved from the setup page".

The page only exists while that screen is open. It closes when you leave the screen. A new PIN is made each time. After 5 wrong PINs it locks; close the screen and open it again for a new PIN. The page never shows a saved key in full, only its last four characters.

The page also lets you:

- download your Wi-Fi and Bluetooth logs (tap a log),
- paste a list of networks to leave out of your logs (the same list as **Settings > Ignored networks**),
- add your own MP3 or WAV alert sounds, or delete them (see [Your own sounds](alerts.md#your-own-sounds)).

The page uses plain HTTP on your local network, protected by the PIN. Only open it on a network you trust.

## Entering keys on the Cardputer

Open **Settings > Keys**, pick a key and press **OK**, then type it. In a text box, **Sym** and a key type the symbol printed on that key, and **Tab** opens a list of every symbol.

| Key on the Keys screen | What it does |
| --- | --- |
| **OK** | Type the key |
| **T** | Test it with the site. Nothing is uploaded |
| **D** | Remove it |

When you save a key, Quartermaster checks it right away. For WiGLE, add both the API name and the API token.

Keys are stored on the Cardputer in a file only your user can read.

## When logs are sent

With **Settings > Send logs** on **Automatic** (the default), finished logs are sent whenever the Cardputer is online. A wardrive's log is sent once you stop the wardrive, never while it is still being written. On a very long drive the log is split into parts of 8 MB, and a finished part may be sent while you still drive.

With **Only when asked**, one **Upload all saved** press on **Logs > All** records the currently eligible saved file and destination pairs in the upload history. That request includes Wi-Fi/Bluetooth, AIR and MESH files, each sent only to the supported sites whose keys are configured at that moment. Wi-Fi and Bluetooth share one WiGLE-format file, so they do not need separate presses. An active recording, empty file, local no-fix record or raw viewer capture is not eligible. A confirmed delivery is not sent again, and a damaged-history review hold remains in place.

The batch remains authorized after an app restart. **Only when asked** still excludes recordings saved later and destinations enabled after the press; press **Upload all saved** again to include those. Uploading one selected log authorizes that file only. Previously accepted WDGWars jobs can still have their status checked, without submitting another file outside the selected request.

With **Automatic**, an unreachable site is retried after 1, 2, 5, 10 and then 15 minutes. A manual batch also retries temporary failures with bounded backoff, stopping after five failed attempts for a file and destination. It then waits for another deliberate Upload press. A refused key pauses that destination until it is repaired. Healthy queued or processing responses do not consume this failure allowance: accepted WDGWars jobs use the separate status-check schedule described above. A processing job does not prevent other eligible files in the batch from being submitted.

**Queued: N uploads** counts file and destination pairs, not files or imported networks. A Wi-Fi/Bluetooth log with three configured sites counts as three uploads. The Sites screen shows the next retry time while authorized work remains, and **Checking upload progress at WDGWars** when it is resuming an accepted job. After that job completes, any remaining aircraft batches in the same authorized file can follow. Queued or processing is not a delivery confirmation. If no eligible pair can be admitted, the screen says **No uploads queued. Check log status.** instead of claiming a transfer started. If the queue cannot be saved, uploads pause and **Upload queue could not be saved. Check storage.** appears; repair storage before retrying.

## Recovering upload history

Quartermaster stores delivery receipts in `uploads.json` beside its `logs` directory. If that history contains damaged entries, it preserves the original in an owner-private `.uploads.json.recovery-…` file before saving any repair. Valid receipts and queued job IDs are retained. Damage to a display or attempt counter does not make an already delivered log upload again.

An entry whose delivery or resume position cannot be trusted shows **Upload history needs review**. Other valid entries continue normally. If the entire history cannot be read as JSON, existing recordings are held for review instead of resending the archive; new recordings can still upload. If the original cannot be preserved or read because of a storage error, uploads pause until storage recovers.

Partial-upload progress is tied to the saved file's size and modification time, separately from permission to upload. Changed values or a missing trustworthy binding require review before that progress can be reused; a changed bound file remains held while its values differ. Complete delivery receipts from older versions stay confirmed. Previously accepted WDGWars jobs without a binding can still have their status checked, but an unbound aircraft job cannot automatically submit more parts: its result is retained for review. A matching binding alone never authorizes an upload with **Only when asked**. After checking the site, deliberately retrying a review-held file can start it again and resend previously accepted content.

Check the affected file on the service's website before retrying it from that file's details with **U**. A general Upload press does not clear these review holds. Keep the recovery copy private: it contains saved filenames and service receipt details. Recovery never deletes or rewrites the original recordings.

If a damaged entry still contains a valid WDGWars job ID and its file binding permits status recovery, its first explicit retry checks **only that job**. The original batch progress stays intact. A completed job cannot establish that the entire file was delivered when its batch history is damaged, so the file remains marked for review. After checking the site's result, another deliberate retry of that individual file starts it again; previously accepted batches may be submitted again. Other held files remain held. An invalid job ID is cleared only by an explicit retry of that file after review.

## Joining your home Wi-Fi

Logs upload over whatever network the built-in Wi-Fi has joined. To join one, open **Settings > Home Wi-Fi**. The list shows the networks heard, strongest first, then the saved ones that are out of range, then **Add a hidden network**.

- **OK** on a network asks for its password and joins it. **Peek** in the text box shows what you typed. A saved network joins with its saved password.
- **D** forgets a network that Quartermaster saved. Networks saved elsewhere, such as in the CardputerZero settings or Raspberry Pi Imager, are left alone.
- Once it joins, Quartermaster offers to add the network to **Ignored networks**, so your home network is never logged or uploaded.
- Automatic uploads and previously authorized manual batches can continue once it joins. Joining Wi-Fi does not authorize future recordings when **Only when asked** is selected. Saved networks join by themselves later, as before.
- Joining never runs during a wardrive, and only the built-in Wi-Fi is used. USB adapters keep scanning.
- WPA2 and WPA3 personal networks and open networks can be joined. Enterprise networks cannot.

## Uploads on the Logs screen

Press **L** on the menu. The line over the list of logs says how the uploads stand, for example "Every log has been sent", "2 uploads waiting" or "Add a key to start uploading". On the right it says **Automatic** or **Manual**, as **Settings > Send logs** is set.

| Where | Upload action |
| --- | --- |
| **Logs > All**, **U: Upload all saved** | Queue every eligible saved file for its configured destinations, regardless of which row is highlighted. A highlighted LOCAL row is still excluded from the batch. |
| **Wi-Fi / BT**, **Aircraft** or **Mesh** filtered list, **U: Upload this log** | Queue only the highlighted saved file. |
| An individual log's details, **Upload this log** or **Retry this log** | Queue only that file. Retry is shown for a refused entry; confirmed receipts stay confirmed. |
| **Sites > Upload all saved** or the saved wardrive summary's **Upload now** | Queue all eligible saved files, as on Logs > All. |

A list containing only LOCAL records shows the local-recording explanation and has no Upload action. In a mixed All list, Upload all saved remains available even with a LOCAL row highlighted; LOCAL records are still excluded.

Press **S** for **Sites**. Each site shows:

- **NO KEY**, **KEY SAVED** or **KEY REFUSED**,
- how many files were sent, are waiting, or were refused,
- the last thing that happened.

| Key on Sites | What it does |
| --- | --- |
| **OK** | Upload all saved |
| **T** | Test your keys |
| **K** | Go to Keys |

Open a log on the Logs screen to see what each site did with it. Its **U** action sends or retries only that log; it does not resend copies already confirmed by a site.

For aircraft logs, delivery and reward credit are separate. Wardrift can accept an upload and report the number of
aircraft it parsed while awarding zero aircraft credit. Quartermaster shows these counts separately when the
service supplies them. A zero Wi-Fi/Bluetooth item count does not reject a confirmed aircraft upload. Missing,
malformed or incomplete aircraft receipts remain unconfirmed, and the original log stays saved.

Up to 1.4.23, Uploads was a screen of its own, with the tile **Uploads** and the key **U** on the menu. Everything it showed is now on the Logs screen and its Sites.

## Common upload messages

| Message | Meaning |
| --- | --- |
| No internet connection | The Cardputer is offline. It tries again later. |
| Check date/time for secure uploads / Certificate date check failed | HTTPS could not verify a certificate's dates. Check the device clock and internet time synchronization. If the clock is correct, the site may need to renew its certificate. Logs stay queued. |
| The clock is not set yet. Will try again | The certificate date check failed. [Check the system clock and retry](#wigle-clock-error). |
| WiGLE did not accept the name and token | Check your WiGLE API name and token. |
| WiGLE already had it / Wardrift already had it | Nothing to do. It counts as sent. |
| Too large for Wardrift (10 MB limit) | Wardrift does not take files this large. |
| Nothing to send. No node gave its own position | A mesh file with nothing WDGWars can take. |
| Wardrift refused the mesh upload (403) | The service refused this request. Read the reason and check the saved Wardrift API key; mesh uses the same key as other uploads. |
| Wardrift is busy with another upload. Will try again | It retries by itself. |

## WiGLE clock error

On CardputerZero, open **Settings > System clock** under **Uploads**. You can also press **I** in **Logs**, **Sites** or **Keys**. Both times are shown in UTC so a time zone difference does not trigger a warning. An amber **TIME!** in the status bar means the device clock and a GPS fix no older than five seconds disagree by more than two minutes. Check both against a trusted clock. Quartermaster never sets the device clock from GPS.

If **Network time (NTP)** is **Off**, stop recording and connect to the internet. Press **OK**, select **Enable** and confirm. This asks the OS to keep network time on. The default choice is **Cancel**. Press **R** to check again. Wait for **Synchronized** to say **Yes** and verify the date before retrying. If the OS denies the request, use the launcher or PuTTY steps below. A clock correction does not rewrite saved logs.

If a saved log stays orange (**Waiting**), open **Settings > Keys**, highlight the saved WiGLE key and press **T**. If the test says **“The clock is not set yet. Will try again”**, check the device date before changing the key. HTTPS checks certificate dates against the system clock. A GPS timestamp in a log can be correct while that clock is wrong.

1. Save and stop any recording. Connect the device to the internet.
2. Compare the device date and time with a trusted clock. On the stock CardputerZero, check **Settings > Date & Time > Network Time** in the launcher. Turn it on if it is off. In PuTTY or another SSH terminal, run `timedatectl status` to check the clock and synchronization.
3. If network time is inactive, this command enables the installed time service and checks its progress after 15 seconds.

   ```sh
   sudo timedatectl set-ntp true && sleep 15 && timedatectl status
   ```

4. Look for the correct date and time, **System clock synchronized: yes** and **NTP service: active**. If it still says **no**, wait a minute and run `timedatectl status` again. If it stays unsynchronized, check the internet connection and the OS time service.
5. Test the saved WiGLE key again. Open **Logs** (**L**). If the file is still waiting, press **U** once to upload. Press **S** for **Sites** or open the log to confirm WiGLE received it. On a Waveshare Pi, hold **K3** in Logs for **Upload all saved** or **Sites**.

A certificate-date failure leaves the log queued. If the date is correct and the same error persists, the site's certificate may be out of date. Keep certificate verification on. Report the exact message and app version without sharing keys or logs.

## On a DIY Raspberry Pi

**Wi-Fi.** The Pi uses the Wi-Fi network you entered in Raspberry Pi Imager. To join another network, open **Settings > Home Wi-Fi** (see [Joining your home Wi-Fi](#joining-your-home-wi-fi)). On a Pi set up by hand without the ready image, [log in to the Pi](../diy.md#log-in) and run `sudo nmtui` instead. A Zero W, Zero 2 W or 3B can only join a 2.4 GHz network.

**Where Keys is.** Open **Settings**, move the joystick up twice to **Keys** and press **OK**. On the **Sites** screen of Logs, **K3** offers **Keys** too.

**Entering keys from your phone or computer.** Open **Settings > Keys** and press **OK** on **Phone / PC setup**. The screen shows the QR code with the PIN under it. To see the address to type into a browser, hold **K3** and choose **Address and PIN**. While the Pi is not on a network, the screen says "Connect the Pi and phone to the same network." **K2** closes the screen, and the page closes with it. While the address and PIN show, the first **K2** goes back to the QR code, so press **K2** twice.

**Entering keys on the Pi.** Move to a key and press **OK**. Then hold **K3** for the keyboard on the screen, or type on a USB keyboard. What you type shows as dots. See [Typing in a text box on a Pi](wardrive.md#typing-in-a-text-box-on-a-pi). On a key, **K3** offers **Test** and **Remove**. Under the list you see whether that key is saved, and what its last test said.

**Uploads on the Logs screen.** In **Logs > All**, **K3** offers **Upload all saved** and **Sites**. Filtered lists and individual log details offer **Upload this log** instead. The Sites screen shows each destination's status. **OK** queues all eligible saved files, and **K3** offers **Test keys** and **Keys**.

**Where the keys are kept.** A ready SD card image keeps them in another folder. See [Files and logs](files.md#on-a-diy-raspberry-pi).

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/keys.png" width="256" alt="Keys on the 1.44inch HAT: Phone / PC setup, then the WiGLE, WDGWars and Wardrift keys"> | <img src="../screens/diy/240/keys.png" width="240" alt="Keys on the 1.3inch HAT: Phone / PC setup, then the WiGLE, WDGWars and Wardrift keys"> |
| <img src="../screens/diy/128/phone-setup.png" width="256" alt="The phone setup screen on the 1.44inch HAT: a QR code with the PIN under it"> | <img src="../screens/diy/240/phone-setup.png" width="240" alt="The phone setup screen on the 1.3inch HAT: a QR code with the PIN under it"> |
