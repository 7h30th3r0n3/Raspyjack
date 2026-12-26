# CardputerZero Companion boot migration

This opt-in migration prepares the pinned CardputerZero CM0 image to run
Pingequa Companion over SYNC-2W v4 (`v0.4.1`, commit
`b529da7fcae00802cc6e989720292a28fb4833b4`). The application package ships
both the zero-build Python SYNC-2W v4 worker and the constrained single-file
C worker source (`qm_sync2w_worker.c` + `sync2w_fast.c`), which can be built
and self-tested locally with `scout_companion_setup.py --build-worker` before
or after approval. Keep working FLOW2 installations unchanged until you are
ready to run this migration and verify the host. See the
[Companion runtime status](Scout-Companion.md).

This is an opt-in migration for the reviewed CardputerZero CM0 image. Installing
Quartermaster does not perform it. It replaces the host ownership of the Scout
C5 connection, not the GPS connection or the application settings. It is not a
Scout firmware flasher and does not apply to DIY displays, ordinary Raspberry
Pi installations, Hackberry or desktop builds.

The migration tool stages boot files and records acceptance. It never reboots,
changes power, drives GPIO, unloads a driver, opens GPS or flashes Scout.
Physical boot, display, controls, GPS, audio and C5 communication still require
hardware testing. Passing the filesystem tests is not physical acceptance.

## Requirements

If an earlier Companion candidate is already approved, use that candidate's
matching setup tool to revoke its approval before upgrading. The approval is
bound to its exact source reference; this build refuses to reuse or remove a
marker owned by a different candidate. Retain the previous package and its
recovery records. Do not delete or rewrite the marker to bypass that check.
This step does not apply to an existing FLOW2 installation.

The host must match the pinned model, kernel, base configuration and M5 display
overlay checked by the existing Scout setup tools. Extra boot directives,
custom pin configuration, an existing boot trial, changed owned files or an
unknown receipt stop the operation. These restrictions are deliberate: this
tool does not guess how another image assigns the same pins.

Before beginning, retain a complete current host backup and establish a usable
recovery route, including access to the boot storage. A failed trial must not
leave the owner dependent on a screen or SSH connection that no longer works.
The image must expose a readable four-byte big-endian
`/proc/device-tree/chosen/bootloader/tryboot` value. If it does not, the tool
refuses to infer a successful trial from a reboot alone. Raspberry Pi describes
that property and the one-time boot mechanism in its
[boot configuration documentation](https://www.raspberrypi.com/documentation/computers/config_txt.html).

Scout firmware preparation is a separate operation:

1. Stop and save any recording, then close Quartermaster and other capture apps.
2. Power CardputerZero fully off and disconnect charging and powered accessories
   before removing or fitting Scout. Never connect Scout USB while it is seated.
3. With Scout detached and powered only through its USB socket, identify the
   actual board, save its entire 4 MB flash including settings, and verify that
   backup. Keep a copy outside the Cardputer too.
4. Build the reviewed Companion extension for Scout Cap. Preserve the exact
   source commit and merged image, flash it separately, and verify readback and
   the board's startup identity. A HELLO version string alone does not prove
   which binary is installed or whether it contains the hub extension.
5. Place protected copies of the verified backup and candidate image on the
   Cardputer. Each file and its ancestor directories must be root-owned and
   not writable by group or others. Neither may be a symlink or hard link.

The migration receipt records the actual hashes of these supplied files and
the reviewed source commit. The `--confirm-firmware-and-recovery` flag records
the operator's confirmation of detached flashing/readback and recovery access.
The host tool does not independently read the C5 flash and does not convert
that confirmation into a claim of device verification.

## Retire the existing FLOW2 owner

Use the installed tools directory for all commands below:

```sh
cd /usr/share/APPLaunch/apps/quartermaster/tools
```

If FLOW2 is currently configured, restore its neutral baseline through its own
setup tool:

```sh
sudo python3 scout_gpio_setup.py --disable
```

This restores the exact saved normal configuration, removes only that owner's
marker and reservation overlay, and retains its disabled receipt and backup.
It does not reboot or release a live firmware-UART owner. Boot the normal image
with Scout detached and confirm that the launcher, display, keyboard, internal
networking and sound work before continuing. Do not manually delete the FLOW2
marker, unload its driver or edit its receipt to bypass this step.

The Companion migration refuses an active or interrupted FLOW2 receipt. It also
refuses any remaining firmware-UART device or loaded firmware-UART module.
Returning to a normal boot is required even if the files were already changed.

## Stage the reservation-only trial

Run the read-only check first:

```sh
sudo python3 scout_companion_migrate.py --check
```

The following command uses placeholders. Replace the paths with the protected
artifact copies and `REVIEWED_SOURCE_COMMIT` with the exact source commit listed
by this build's Companion profile. The tool rejects a different commit. Do not
use the upstream release tag or a HELLO version in place of the commit.

```sh
sudo python3 scout_companion_migrate.py --stage \
  --firmware-backup /root/scout-backup.bin \
  --firmware-image /root/scout-companion.bin \
  --firmware-source REVIEWED_SOURCE_COMMIT \
  --confirm-firmware-and-recovery
```

Staging leaves `config.txt` byte-for-byte unchanged. It copies the pinned
`scout-header-reserve.dtbo` and creates an owned `tryboot.txt` containing the
saved normal configuration followed only by:

```text
[all]
dtoverlay=scout-header-reserve
```

That overlay retains the display's primary SPI chip select on BCM8, frees BCM7
from the secondary SPI chip select, and disables the secondary SPI device and
auxiliary GPIO chip-select owner. It does not add the FLOW2 firmware UART or
change the existing audio, keyboard, GPS, I2C, I2S, Wi-Fi or USB directives.

Backups and a receipt are kept under
`/var/lib/quartermaster/scout-companion-migration` with protected permissions.
Ownership intent is written before any boot file changes. Existing files are
never silently replaced. An interrupted action must be reviewed or rolled back
before continuing; rerunning promotion does not skip a missing acceptance step.

## Accept two separate trial boots

The tool does not request a reboot. Use the image's separately reviewed
one-time `tryboot` procedure with physical access and a recovery route ready.
Do not alter `autoboot.txt`, change partitions, or replace the normal
configuration to force the trial. A normal boot must remain available until
promotion.

First test with Scout detached. Verify the display, keyboard and audio. Keep
Quartermaster closed when recording acceptance. The existing top-port power
control must already be in its reviewed state; the migration tool will not
change it to satisfy a check.

On the reviewed `leds-gpio` driver, a binary control can read `255` for ON even
when `max_brightness` is `1`. The check verifies the bound driver, binary range
and inactive trigger before accepting either `1` or `255` as ON. The header
USB mux must read OFF (`0`) and the power control must read ON. Do not rewrite
brightness simply to make an ON value read `1`; the tool deliberately performs
no such normalization. An unknown driver, active trigger or unexpected value
stops acceptance.

```sh
sudo python3 scout_companion_migrate.py --accept-trial detached \
  --confirm-physical-checks
```

Next return to the normal baseline boot. Power fully off before fitting the
separately verified Scout, keep Scout USB empty, and confirm normal startup and
GPS with the cap seated. Then perform a separate reservation-only trial boot
with Scout seated. Check the display, keyboard, audio and GPS again. Close the
app before recording this second acceptance:

```sh
sudo python3 scout_companion_migrate.py --accept-trial seated \
  --confirm-physical-checks
```

Each acceptance requires a different kernel boot ID, the actual tryboot flag,
the reviewed device-tree pin ownership, no firmware-UART owner and the expected
header mux/power state. It reads the BCM7, BCM22 and protected BCM23 function
registers through a read-only mapping and requires all three to be inputs.
There is no write-enabled GPIO mapping, reset pulse or corrective pin action.

The physical confirmation flag is an operator attestation, not an automated
measurement of sound, working controls or a GPS fix. A warm reboot also does
not establish that cold-start behavior has been tested.

## Promote, reboot and approve separately

Promotion is available only from the accepted seated trial boot:

```sh
sudo python3 scout_companion_migrate.py --promote
```

It removes its exact owned trial file, atomically replaces the normal config
with the reservation-only candidate, preserves the exact original backup and
records that a subsequent normal boot is still required. It creates no
Companion approval marker. If interrupted, approval stays blocked and the
rollback command can restore owned files.

Perform a separate normal boot, confirm display, keyboard, audio and GPS, then
close Quartermaster and record the result:

```sh
sudo python3 scout_companion_migrate.py --verify-boot --confirm-physical-checks
sudo python3 scout_companion_setup.py --build-worker
sudo python3 scout_companion_setup.py --check
sudo python3 scout_companion_setup.py --approve --firmware-source REVIEWED_SOURCE_COMMIT
```

Running `--build-worker` is optional: when the root-owned C worker and matching
source-bound receipt exist under `/var/lib/quartermaster/scout-companion/`,
Quartermaster prefers it automatically and falls back to the vendored Python
SYNC-2W v4 worker otherwise. To remove an unchanged owned C worker later, run
`sudo python3 scout_companion_setup.py --remove-worker`.

For a host that used this migration owner, approval requires a completed
normal-boot receipt, unchanged config and overlay, and the same firmware source
reference as the current app. A trial, interrupted transaction, missing backup,
altered firmware artifact or changed boot file blocks approval. Independently
prepared compatible hosts without a migration receipt retain their existing
read-only prerequisite checks.

Only then test the C5 through the app. Use a short Scanner session before a
separate dedicated Hub session with one known compatible leaf. Confirm fresh
identity, correct role, record delivery, GPS, normal stop/reopen behavior and
port release. Extend testing to USB changes and long sessions afterward.
The migration receipt does not establish reception, ESP-NOW pairing, observation
timing, geotagging correctness or long-duration reliability.

## Rollback and interrupted transactions

Stop on a black screen, failed controls, new GPS/audio problems, incorrect pin
ownership, unexpected power behavior or transport instability. If the UI still
works, save recordings and close the application first. Fully power off before
detaching Scout; keep its USB disconnected. Return to a normal baseline boot
or use the previously prepared boot-storage recovery route as appropriate.

If Companion approval exists, revoke it before changing boot ownership:

```sh
sudo python3 scout_companion_setup.py --revoke
sudo python3 scout_companion_migrate.py --rollback
```

Rollback restores the exact saved neutral `config.txt`, removes only the exact
owned `tryboot.txt` and reservation overlay, and keeps receipts and firmware
backups. It does not restore Scout firmware, enable FLOW2, reboot or change live
pin ownership. Its actions are repeatable after an interruption. Files edited
by another owner are retained, and automatic cleanup refuses to overwrite them.

If interruption occurred before the first receipt was durable, no boot files
have been changed. Unrecorded private artifacts are retained for review rather
than guessed at or automatically deleted. Unknown receipt schemas and states
also fail closed. Do not edit receipts to make a failed check pass.

To restore the old working FLOW2 combination, separately restore and verify the
saved Scout firmware while detached, return to the neutral host baseline, then
use `scout_gpio_setup.py --enable` through its existing disabled receipt. Its
normal reboot and physical checks still apply. The app may remain installed
because the FLOW2 runtime remains supported.

A completed rollback permits a new staged trial. The previous receipt is
archived and its backups retained; a new transaction must repeat the detached,
seated and normal-boot acceptance sequence. Do not delete an active receipt to
start over.
