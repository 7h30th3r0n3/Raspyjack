# Files and logs

[Back to the guide](README.md)

Everything Quartermaster writes is in the `quartermaster` folder in your home folder (`~/quartermaster`). Your settings and keys are in `~/.config/quartermaster`. Removing the app keeps all of them.

## The quartermaster folder

| File | What it is |
| --- | --- |
| `logs/quartermaster_<date>-<time>.wigle.csv` | The wardrive, in the WiGLE format (WigleWifi-1.6). This is what goes to WiGLE, WDGWars and Wardrift. |
| `logs/quartermaster_<date>-<time>.summary.csv` | One line per device: name, security, channel, first and last seen, and the strongest and weakest sighting with position and time. For you, not uploaded. |
| `logs/quartermaster_<date>-<time>.aircraft.json.gz` | The aircraft of the wardrive, for WDGWars and Wardrift. |
| `logs/quartermaster_<date>-<time>.aircraft.csv` | One line per aircraft, for you. |
| `logs/quartermaster_<date>-<time>.mesh.json.gz` | The Meshtastic and MeshCore nodes of the wardrive, for WDGWars and Wardrift. |
| `logs/quartermaster_<date>-<time>.mesh.csv` | One line per mesh node, for you. |
| `aircraft/quartermaster_<date>-<time>.track.csv` | A capture from the [aircraft viewer](aircraft-and-lora.md#aircraft-viewer): one line per position heard. Never uploaded. |
| `aircraft/quartermaster_<date>-<time>.frames.avr` | The raw Mode S frames of that capture. Never uploaded. |
| `listen/quartermaster_<date>-<time>_<frequency>MHz_<mode>.wav` | A recording from [Listen](aircraft-and-lora.md#listen): what was heard, as 16-bit sound on one channel. Never uploaded. |
| `recon/recon_<date>-<time>.jsonl` | What Recon flagged. |
| `recon/drive_<date>-<time>.jsonl` | What Drive Alerts found during a wardrive, alerted or not. Never uploaded. |
| `uploads.json` | Which site already has which file. |
| `wifi-names.json` | Private local history of names actually observed for exact Wi-Fi access-point addresses. Used only for historical display hints; never uploaded. |
| `errors.log` | The reason, when something goes wrong. Attach it when you report a problem. |

Files whose name starts with a dot in `logs` are wardrives still being written. After a crash or a power cut, Quartermaster finishes that log the next time it opens and says "Finished the log of your last wardrive."

On a very long drive, Quartermaster keeps at most 25,000 devices in memory, or 35,000 with **Full track**. Then a device that has not been heard for 2 minutes is let go. It stays in the log and the summary. If it is heard again later, it counts as a new device, so the counters and the summary can list it twice.

A log is split into parts at 8 MB, so that every site accepts it. Each new part is a new file, named after the time of its first row. A `-1`, `-2` and so on is only added when that name is already taken, for example when two files start in the same second.

## Remembered Wi-Fi names

`wifi-names.json` keeps up to 20,000 names for exact access-point addresses. A name stops being offered as a hint after 90 days without another named observation. Expired entries are removed when the cache is loaded and rewritten; this is not a scheduled deletion while the app is closed. An entry contains the address, the name and when that name was heard; it contains no GPS coordinates, passwords or upload keys. On Linux the file is created with owner-only permissions. It is not included in uploads or phone log downloads.

The screen marks an unconfirmed historical name as **Previously:**. Only an actual named observation refreshes the history; repeated hidden sightings do not prove the old name is still in use. Names learned by Wardrive and Recon share this cache. Ignored or filtered Wardrive observations do not add entries. Existing recording files are not read to populate it.

File loading and saving run on a background worker. Scan callbacks use bounded memory lookups and updates; there is no per-observation disk write. Saves are grouped at roughly one-minute intervals and on normal app exit. A power loss can lose the most recent cache updates without changing the recording's recovery behavior. A missing, unreadable or malformed history file leaves the app able to record normally.

The cache is independent of recordings. Deleting or discarding a drive does not erase remembered names. To clear it, close Quartermaster completely and remove only `~/quartermaster/wifi-names.json`. On a ready DIY image, use the app's data folder described below. The next session learns names again. Keep this file private if sharing diagnostic files; access-point addresses and names may identify places even though this cache stores no coordinates.

## How rows are chosen

By default each device has at most two rows in a log: its **strongest** sighting (the closest pass) and its **weakest** (the far edge of its range), each with its own position and time. A very weak sighting (below -92 dBm), or one whose position is less sure than 25 m, is not used as the far edge. With **Settings > Rows per device** on **Full track**, more rows are added as you move.

Every row needs a fresh GPS fix and a set clock, so WiGLE accepts every row.

## The settings folder

| File | What it is |
| --- | --- |
| `~/.config/quartermaster/config.json` | Your settings. |
| `~/.config/quartermaster/accounts.json` | Your upload keys. Only your user can read it. |
| `~/.config/quartermaster/stats.json` | What [Stats](stats.md) read last from each site, one number a day for the growth, and your Wardrift sign-in. Never your password. Only your user can read it. |
| `~/.config/quartermaster/logos` | The WiGLE and WDGWars logos that Stats read from the two sites. |

## Copying logs off the Cardputer

- Open the [phone setup page](uploads.md#entering-keys-from-your-phone-or-computer-easiest) and tap a log to download it. The page offers the WiGLE logs and summaries.
- Or use SFTP (file transfer over SSH) from a computer, and copy the `~/quartermaster/logs` folder.

## Deleting a log

On the Logs screen, open the log and press **D**. Its summary file is deleted with it.

To end a wardrive and keep none of it, choose **Stop, don't save** when you stop it. See [Wardriving](wardrive.md#stopping-without-saving).

## On a DIY Raspberry Pi

**On a ready SD card image,** Quartermaster runs under its own account, `_quartermaster`, and not under your login. So its files are not in your home folder:

| What | Where on a ready image |
| --- | --- |
| Logs, Recon and Drive Alert files, aircraft captures, Listen recordings, `uploads.json` and `errors.log` | `/var/lib/quartermaster/quartermaster` |
| Your settings, your upload keys and what Stats read last | `/var/lib/quartermaster/.config/quartermaster` |

Your login has a link called `quartermaster` in its home folder. So `~/quartermaster/logs`, `~/quartermaster/recon`, `~/quartermaster/aircraft` and `~/quartermaster/listen` are the folders above, and your login may read the files in them. The settings, the keys and `errors.log` can only be read with `sudo`, for example `sudo cat ~/quartermaster/errors.log`.

**After a manual install,** Quartermaster runs under your own login. Its files are in your home folder, as on the CardputerZero.

**Copying logs off the Pi.** Use the phone setup page, as on the CardputerZero. Or copy them to your computer over SSH, as [Log in](../diy.md#log-in) in the DIY guide shows. It copies the saved drives, the Recon and Drive Alert logs and the aircraft captures.

**What is in a log.** A Pi makes no mesh files (`.mesh.json.gz` and `.mesh.csv`), because it has no Cap LoRa-1262. The first line of each WiGLE log names the device it was made on. On a Pi that is the Pi's model, such as "Raspberry Pi Zero 2 W Rev 1.0", with the size of the HAT's screen.
