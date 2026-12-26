# CardputerZero framebuffer startup on Kali

[Back to the guide](README.md)

## The reported failure

[Issue #40](https://github.com/valleytechsolutions/Quartermaster/issues/40) describes
Quartermaster 1.5.9 failing before it draws on Kali Cyberdeck CardputerZero
v0.11.0, using aarch64 and Python 3.14.10. The launcher continued showing its
loading spinner. Starting the app in a terminal exposed `SystemError: buffer
overflow` at `FBIOGET_FSCREENINFO` in `quartermaster/ui/display.py`.

This particular failure happens while opening the display, before starting GPS
or wardriving. A spinner alone does not identify the cause. The traceback is the
useful distinction from a missing framebuffer, a permissions problem or another
startup failure.

## The affected Kali image

The report refers to the community-maintained
[Kali Cyberdeck CardputerZero v0.11.0 release](https://github.com/on-my-machine-works/kali-on-cardputerzero/releases/tag/v0.11.0).
Its release notes identify Kali Rolling arm64 for the CardputerZero v5 / CM0,
Linux `6.18.39+rpt-rpi-v8`, and the built-in 320 by 170 display. Python 3.14.10 is
the version reported in issue #40. The image's
[tagged build script](https://github.com/on-my-machine-works/kali-on-cardputerzero/blob/v0.11.0/build.sh)
installs `python3` without pinning that interpreter version, so a later package
update or image rebuild can have a different Python version.

On this image, `/dev/fb0` belongs to HDMI. The internal LCD is exposed through
`/dev/fb_lcd`, a stable link to its framebuffer. The image includes an
[open-call redirect helper](https://github.com/on-my-machine-works/kali-on-cardputerzero/blob/v0.11.0/src/libcz_fb_lcd.c)
for older applications that assume `/dev/fb0`; it does not replace the framebuffer
ioctl ABI. Quartermaster's explicit `APPLAUNCH_LINUX_FBDEV_DEVICE` setting selects
the LCD directly. The diagnostic command below uses that setting and does not
need an extra preload library or a change to the image's launcher configuration.

## What the correction changes

Linux returns a complete `fb_fix_screeninfo` record for the fixed-information
ioctl. Its size and alignment depend on the calling process's native
`unsigned long` ABI. The full record occupies 68 bytes with a 32-bit long and
80 bytes with a 64-bit long. Its pixel stride is at byte 44 or 48 respectively.
The old partial format reserved only 60 bytes on the reported 64-bit system.
The kernel definition also contains fields after the stride, so only allocating
enough space for fields the app reads is insufficient.
[Linux framebuffer ABI definition](https://github.com/torvalds/linux/blob/master/include/uapi/linux/fb.h)

The old unpacking also read only 16 bits of the 32-bit pixel stride on these
little-endian systems. That preserved the LCD's 640-byte stride, so it does not
explain the reported startup failure; the complete layout also fixes this
separate truncation for larger strides.

The correction reserves the complete native record, including its padding and
reserved fields. It continues using the full 160-byte variable-information
record. The process ABI determines the layout, rather than assuming that a
64-bit kernel means every app is also a 64-bit process. Python documents the
need for a correctly sized mutable ioctl buffer.
[Python 3.14 ioctl documentation](https://docs.python.org/3.14/library/fcntl.html#fcntl.ioctl)

The display still uses the existing Pillow RGB565 conversion and framebuffer
mapping. It now checks the reported pixel layout, stride, visible dimensions
and memory bounds before drawing, and respects a nonzero visible viewport
offset. Unsupported layouts fail with an explanation instead of drawing at
incorrect offsets. This code does not select a new mode or change kernel display
settings. Waveshare SPI displays and their RaspyJack display bridge have separate
drivers and are unaffected by this framebuffer correction.

Initialization errors close the file descriptor. If clearing the screen fails
during shutdown, the mapping and descriptor are still closed. A repeated close
does not close a reused file descriptor. An ioctl `SystemError` is reported through
Quartermaster's existing startup-error path, which prints a display/control
message to standard error and returns exit status 2. How that message appears in
a graphical launcher depends on the launcher; Quartermaster does not control
its spinner.

## Capture the startup error

Close any existing Quartermaster session first. On the Kali image named in the
report, run:

```sh
cd /usr/share/APPLaunch/apps/quartermaster
APPLAUNCH_LINUX_FBDEV_DEVICE=/dev/fb_lcd python3 -X faulthandler -m quartermaster --no-splash
```

Use the framebuffer path configured by your launcher if it differs. The path
override remains supported; this fix does not require renaming devices, replacing
an operating-system image, or changing Scout/GPS settings. Share the traceback,
Quartermaster version, Python version and OS image version when reporting a
failure. Do not include keys, recordings or location data.

## What has and has not been validated

The regression tests use simulated ioctl records for both ABI widths, including
kernel writes to the last byte, independent field offsets, padded scanlines,
visible offsets and invalid geometry. They also check exact RGB565 bytes,
cleanup after failures and the terminal diagnostic/exit path. Independent C
checks against Linux's installed header confirm the ABI sizes and relevant
offsets.

The reporter's small buffer-size workaround restored startup on two Kali SD
cards. That report supports the identified cause; it is not physical acceptance
of this broader correction. The corrected package still needs a real Kali
launch, display, keyboard and exit check. No Kali installation or device flash
was performed as part of these software checks.
