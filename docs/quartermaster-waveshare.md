# Quartermaster on the Waveshare HATs

RaspyJack launches the full Quartermaster Pi app on both supported joystick displays:

| RaspyJack display profile | Hardware | Native image |
| --- | --- | --- |
| `ST7735_128` | Waveshare 1.44-inch LCD HAT | 128 × 128 |
| `ST7789_240` | Waveshare 1.3-inch LCD HAT | 240 × 240 |

This integration uses `quartermaster-pi`. CardputerZero uses the separate `quartermaster` package, framebuffer and keyboard handoff. Scout Cap is a CardputerZero accessory and is not enabled by these DIY changes.

## Install and open

1. Confirm that RaspyJack's own menu and joystick work with the selected display profile. Update RaspyJack as a complete installation: the menu, LCD driver and Quartermaster payload must come from the same revision. Updating only the Quartermaster Debian package cannot add a missing RaspyJack display bridge.
2. Open **Payload → reconnaissance → Quartermaster**. Accept the install or update prompt when offered. The installer builds the Pi package from the included, pinned Quartermaster source. APT may download its dependencies. Setup grants the regular login account hardware/radio access; it does not replace RaspyJack's boot application.
3. RaspyJack checks that `quartermaster-pi` is installed and that its display bridge imports successfully under the selected login account. It keeps its existing display and buttons while doing this. A failed check displays an error and leaves the menu usable.
4. Wait for Quartermaster to open. Before its first complete frame, **K2** cancels startup; otherwise a missing first frame times out after 45 seconds. After the first frame, K2 is Quartermaster's normal Back control and does not forcibly terminate a recording.

Press the joystick or K1 to select, K2 to go back, tap K3 for Home, and hold K3 for actions or text entry. To leave, return to Quartermaster's home screen, press K2 or Esc, select **Quit**, and confirm. A recording must finish saving before exit. RaspyJack redraws its menu and accepts fresh key presses. A second launch uses the same account, saved settings and logs.

Quartermaster 1.5.11 replaces the DIY main-menu grid with a compact list and bounded paging on both HAT sizes. The live wardrive shows Wi-Fi, Bluetooth and their combined total while retaining GPS/timer status, receiver counts, alerts and detailed lists. LoRa-only recordings keep their own node/packet counters. These display changes do not alter CardputerZero's layout or RaspyJack's ownership of the HAT.

Recording without GPS remains Off by default. The optional modes keep unlocated observations in a local summary and, when selected, local row files. Missing summary positions stay blank; local row files contain no position columns. These files have no upload destination and do not relax the fix requirement for geolocated WiGLE rows. [Local recording choices](../vendor/quartermaster/docs/guide/local-recordings.md).

The account is the sudo caller, the sole regular login on a service installation, or the user explicitly selected by `RJ_QUARTERMASTER_USER`. Quartermaster records under `~/quartermaster/logs/` in that account. Do not run a second Quartermaster process alongside the payload.

## Language previews

Quartermaster starts in English and retains the twelve separate non-English previews introduced in 1.5.9 under **Settings > Screen > Language**. The selected language is saved under the same login account and applies to the applicable core, node, Recon and radio screens. It does not change RaspyJack menus, input mapping, recordings, radio settings or platform availability. The translations remain drafts; both native HAT displays still need reading checks, including stop/save/discard and power instructions. [Language coverage and review](../vendor/quartermaster/docs/guide/languages.md).

## Repair an incomplete Pi installation

The Waveshare menu no longer silently falls back to opening GPIO and SPI from a second application. An old or incomplete Pi package must be updated or repaired before launch.

| On-screen result | Next step |
| --- | --- |
| Pi package missing | Install the matching Pi package through the payload. Check that the Cardputer package was not installed on the DIY Pi. |
| Pi display link missing or failed | Reinstall the matching Pi package and review the system journal for an import or permission error. |
| Pi display check timed out | Let other package operations finish and retry. Inspect the journal if it recurs. |
| No display frame / no complete frame / app exit | Review the app's startup error in the RaspyJack service journal; verify that the complete RaspyJack integration and Pi package are installed. |
| Setup failed | Review RaspyJack's payload log for the package build or APT error. |

To reinstall the version bundled with this RaspyJack checkout, close Quartermaster and run the following **from the RaspyJack installation directory**:

```sh
sudo /bin/bash scripts/install_quartermaster.sh --target pi --repair
```

The explicit repair option reinstalls an equal version or upgrades an older version. It refuses to downgrade a newer Quartermaster package and refuses to replace the other hardware variant. For a newer installed version, obtain and reinstall that same official Pi package instead. Repair preserves the device owner's Quartermaster data and existing package configuration; it does not delete recordings.

These commands inspect the package and recent service output without changing hardware:

```sh
dpkg-query -W -f='${Package} ${Version}\n' quartermaster-pi
journalctl -u raspyjack.service -b --no-pager -n 80
```

If RaspyJack was started from a terminal, inspect that terminal's output instead. Review logs locally before sharing an error report; omit upload credentials and location or observation data. Include the RaspyJack revision, Pi package version, display profile and exact error text. A blank screen alone does not establish whether the cause is a missing dependency, an older integration, a display-driver mismatch or a hardware problem.

## Display and input ownership

`payloads/reconnaissance/Quartermaster.py` creates an anonymous Unix socket pair and passes one endpoint to the regular-user app as `QUARTERMASTER_HAT_FD`. The installed `quartermaster.ui.hat_link.HatLink` uses that endpoint instead of importing the standalone HAT GPIO/SPI driver. No TCP port or filesystem socket is created.

RaspyJack owns the initialized LCD, backlight and button pins throughout the session. It accepts only complete, fixed-size native RGB frames: 49,152 bytes for 128 × 128, or 172,800 bytes for 240 × 240. Incomplete frames are never drawn. The existing LCD driver converts the image to the panel's format and retains RaspyJack's screen-flip setting. Quartermaster frames are not sent to RaspyJack's image mirror.

The parent samples its live joystick/button mapping and sends logical key bytes. Held launch keys are ignored; confirmation keys do not auto-repeat. Arrow repeat, short K3/Home and held K3/actions remain distinct. RaspyJack freezes its own refresh while the payload runs, then releases the display lock, clears old input and redraws the menu on exit or an error. An incompatible LCD call is reported instead of escaping the return path.

The first-frame deadline bounds startup failures. There is deliberately no frame-inactivity timeout after that: an unchanged menu or recording screen can be valid. Normal exit goes through Quartermaster's save/quit flow. A cancelled or failed startup closes the private connection and reaps the child process.

## Software checks and physical acceptance

Run the integration checks on Linux with Pillow and NumPy installed:

```sh
python3 -m unittest discover -s tests -p 'test_quartermaster*.py'
```

The additional Waveshare tests exercise both profiles, both flip settings and repeated launch/quit with the real Quartermaster app, `HatLink` and RaspyJack LCD driver. SPI/GPIO, radio workers, keyboard discovery and network access are replaced or blocked. The tests also cover missing/invalid Pi installations, startup timeout/cancel, partial frames, driver-call errors, and package repair without downgrades or removing the other variant. Existing tests cover the Cardputer framebuffer and keyboard return path.

To run the same app test against the package contents rather than the source tree:

```sh
package=$(python3 vendor/quartermaster/tools/build_deb.py --target pi --out build)
mkdir -p build/pi-check
dpkg-deb -x "$package" build/pi-check
RJ_QUARTERMASTER_TEST_APP="$(realpath build/pi-check/usr/lib/quartermaster/app)" \
    python3 -m unittest discover -s tests -p 'test_quartermaster*.py'
```

Package extraction performs no installation. These tests establish the software handoff and failure handling, not physical display or radio acceptance. On each real HAT, verify the initial menu, a short recording and save, return to RaspyJack, responsive controls, and a second successful launch. Check any configured display rotation separately. Hardware acceptance for this repair remains open until those checks are completed on both HATs.
