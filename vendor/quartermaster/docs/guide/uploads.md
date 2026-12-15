# Uploads

[Back to the guide](README.md)

Quartermaster can send your logs to three sites by itself: **WiGLE**, **WDGWars** and **Wardrift**. Use any one of them, or all three.

| What | WiGLE | WDGWars | Wardrift |
| --- | --- | --- | --- |
| Wi-Fi and Bluetooth logs | Yes | Yes | Yes |
| Aircraft | No | Yes | Yes |
| Mesh nodes | No | Yes | Yes |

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

With **Settings > Send logs** on **Automatic** (the default), finished logs are sent whenever the Cardputer is online. A wardrive's log is sent once you stop the wardrive, never while it is still being written. On a very long drive the log is split into parts of 8 MB, and a finished part may be sent while you still drive. With **Only when asked**, press **U** on the Logs screen or on the summary of a wardrive.

If a site cannot be reached, Quartermaster tries again later, waiting longer each time (1, 2, 5, 10 and 15 minutes).

## Joining your home Wi-Fi

Logs upload over whatever network the built-in Wi-Fi has joined. To join one, open **Settings > Home Wi-Fi**. The list shows the networks heard, strongest first, then the saved ones that are out of range, then **Add a hidden network**.

- **OK** on a network asks for its password and joins it. **Peek** in the text box shows what you typed. A saved network joins with its saved password.
- **D** forgets a network that Quartermaster saved. Networks saved elsewhere, such as in the CardputerZero settings or Raspberry Pi Imager, are left alone.
- Once it joins, Quartermaster offers to add the network to **Ignored networks**, so your home network is never logged or uploaded.
- Uploads start as soon as it joins. Saved networks join by themselves later, as before.
- Joining never runs during a wardrive, and only the built-in Wi-Fi is used. USB adapters keep scanning.
- WPA2 and WPA3 personal networks and open networks can be joined. Enterprise networks cannot.

## Uploads on the Logs screen

Press **L** on the menu. The line over the list of logs says how the uploads stand, for example "Every log has been sent", "2 uploads waiting" or "Add a key to start uploading". On the right it says **Automatic** or **Manual**, as **Settings > Send logs** is set. **U** uploads now.

Press **S** for **Sites**. Each site shows:

- **NO KEY**, **KEY SAVED** or **KEY REFUSED**,
- how many files were sent, are waiting, or were refused,
- the last thing that happened.

| Key on Sites | What it does |
| --- | --- |
| **OK** | Upload now |
| **T** | Test your keys |
| **K** | Go to Keys |

Open a log on the Logs screen to see what each site did with it, and press **U** to send it again.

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
| Wardrift takes mesh nodes only from a node key | Wardrift refused mesh nodes with this kind of key. |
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
5. Test the saved WiGLE key again. Open **Logs** (**L**). If the file is still waiting, press **U** once to upload. Press **S** for **Sites** or open the log to confirm WiGLE received it. On a Waveshare Pi, hold **K3** in Logs for **Upload now** or **Sites**.

A certificate-date failure leaves the log queued. If the date is correct and the same error persists, the site's certificate may be out of date. Keep certificate verification on. Report the exact message and app version without sharing keys or logs.

## On a DIY Raspberry Pi

**Wi-Fi.** The Pi uses the Wi-Fi network you entered in Raspberry Pi Imager. To join another network, open **Settings > Home Wi-Fi** (see [Joining your home Wi-Fi](#joining-your-home-wi-fi)). On a Pi set up by hand without the ready image, [log in to the Pi](../diy.md#log-in) and run `sudo nmtui` instead. A Zero W, Zero 2 W or 3B can only join a 2.4 GHz network.

**Where Keys is.** Open **Settings**, move the joystick up twice to **Keys** and press **OK**. On the **Sites** screen of Logs, **K3** offers **Keys** too.

**Entering keys from your phone or computer.** Open **Settings > Keys** and press **OK** on **Phone / PC setup**. The screen shows the QR code with the PIN under it. To see the address to type into a browser, hold **K3** and choose **Address and PIN**. While the Pi is not on a network, the screen says "Connect the Pi and phone to the same network." **K2** closes the screen, and the page closes with it. While the address and PIN show, the first **K2** goes back to the QR code, so press **K2** twice.

**Entering keys on the Pi.** Move to a key and press **OK**. Then hold **K3** for the keyboard on the screen, or type on a USB keyboard. What you type shows as dots. See [Typing in a text box on a Pi](wardrive.md#typing-in-a-text-box-on-a-pi). On a key, **K3** offers **Test** and **Remove**. Under the list you see whether that key is saved, and what its last test said.

**Uploads on the Logs screen.** On Logs, **K3** offers **Upload now** and **Sites**. The Sites screen shows the CardputerZero layout. **OK** uploads now, and **K3** offers **Test keys** and **Keys**.

**Where the keys are kept.** A ready SD card image keeps them in another folder. See [Files and logs](files.md#on-a-diy-raspberry-pi).

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/keys.png" width="256" alt="Keys on the 1.44inch HAT: Phone / PC setup, then the WiGLE, WDGWars and Wardrift keys"> | <img src="../screens/diy/240/keys.png" width="240" alt="Keys on the 1.3inch HAT: Phone / PC setup, then the WiGLE, WDGWars and Wardrift keys"> |
| <img src="../screens/diy/128/phone-setup.png" width="256" alt="The phone setup screen on the 1.44inch HAT: a QR code with the PIN under it"> | <img src="../screens/diy/240/phone-setup.png" width="240" alt="The phone setup screen on the 1.3inch HAT: a QR code with the PIN under it"> |
