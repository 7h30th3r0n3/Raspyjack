# Optional HackRF host tools

Quartermaster's HackRF aircraft receiver needs two host programs: `hackrf_transfer` and a compatible
FlightAware `dump1090-fa` or `dump1090`. These are optional. The ordinary RTL-SDR/system aircraft source,
Wi-Fi scanning, Bluetooth, Scout Cap and GPS do not require this setup.

This guide prepares **HackRF host release 2026.01.3** on native Debian 13 Linux, including arm64. It builds
the host library and tools together, stages the result without administrator privileges, and gives a
separate installation step. It does not download source automatically, flash a radio, start a service,
replace the system `libhackrf`, or change Quartermaster's scanning settings.

## Choose a compatible release

Debian 13's normal `hackrf` package is **2024.02.1-3**. It is available for arm64, but predates official
HackRF Pro support. Great Scott Gadgets added Pro support in **2026.01.1**; **2026.01.3** also fixes mixer
frequency-lock failures. Use matching tools and library from the same supported release when preparing
a Pro receiver. An existing HackRF One setup does not need replacing merely because this guide exists.
See the [Debian package](https://packages.debian.org/trixie/hackrf) and
[official releases](https://github.com/greatscottgadgets/hackrf/releases).

The pinned release uses HackRF Pro's legacy compatibility mode. `hackrf_transfer` receives signed
8-bit I and 8-bit Q samples, also called CS8. It does not silently switch the input stream to 16-bit
samples. Quartermaster converts CS8 to UC8 for FlightAware's file input. A future extended-precision
mode would need its own compatible conversion and validation.
See [2026.01.3 transfer source](https://github.com/greatscottgadgets/hackrf/blob/v2026.01.3/host/hackrf-tools/src/hackrf_transfer.c).

A PortaPack must be in **HRF / HackRF USB mode**. Its standalone ADS-B app is a different receiver.
Check the radio or PortaPack maker's firmware compatibility instructions separately. Building the
host tools below does not update that firmware, and these instructions contain no firmware-flashing step.

## Check the decoder before replacing anything

Quartermaster checks the FlightAware identity and required options before starting its HackRF pipeline.
The decoder must support `--ifile -`, `--iformat UC8`, `--raw`, `--no-fix` and `--version`.
A program called `dump1090` can be a different fork; its filename alone is insufficient.

An existing compatible FlightAware decoder can stay installed. A FlightAware build reporting
`unknown` as its version is not, by that word alone, evidence that it lacks the required capabilities.
Use the application readiness check and inspect that binary's help. Do not replace a working decoder
with a daemon package just to obtain a different version label.

FlightAware **v11.1** provides a reproducible source option when a compatible decoder is absent. Its
build system supports trixie and arm64, its file input uses UC8, and its decoder runs at 2.4 MS/s.
The `--raw` output is a flushed stream of `*<hex>;` messages. Its normal Debian package also includes
service and web integration, so review those effects before installing it on a handheld that already
manages radio ownership. Follow the [FlightAware build instructions](https://github.com/flightaware/dump1090/tree/v11.1)
for that separate component. The host-tool build below leaves the decoder untouched.

## Prepare the source and build dependencies

Obtain the official [v2026.01.3 source](https://github.com/greatscottgadgets/hackrf/tree/v2026.01.3) on a
computer with internet access. The commands below expect a local Git checkout at `$HOME/src/hackrf`,
already checked out at the release commit. Copying that checkout from another machine is sufficient;
the build itself needs no network connection.

The exact release commit is:

```text
1cfe7dfe98d333450217d50e3f3a1ad0702e000f
```

Review the dependencies with an APT simulation first:

```sh
sudo apt-get -s install --no-remove build-essential cmake pkg-config libusb-1.0-0-dev libfftw3-dev binutils python3 git
```

If the proposed package changes are suitable, install those same dependencies without `-s`.
This is a host build dependency operation. It does not require a HackRF to be attached.

## Build and stage without installing

Run the following in Bash as a normal user. Keep the shell open for the verification and optional
installation steps, because `work`, `stage` and `prefix` identify this particular build. The source
checkout must be clean, and the build uses a fresh temporary directory.

```sh
source_dir="$HOME/src/hackrf"
expected_commit=1cfe7dfe98d333450217d50e3f3a1ad0702e000f
prefix=/opt/quartermaster-hackrf/2026.01.3

test "$(git -C "$source_dir" rev-parse HEAD)" = "$expected_commit" &&
test -z "$(git -C "$source_dir" status --porcelain --untracked-files=normal)" &&
work=$(mktemp -d "${TMPDIR:-/tmp}/quartermaster-hackrf-build.XXXXXXXX") &&
stage="$work/stage" &&
cmake -S "$source_dir/host" -B "$work/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DRELEASE=2026.01.3 \
  -DCMAKE_INSTALL_PREFIX="$prefix" \
  -DCMAKE_INSTALL_LIBDIR=lib \
  '-DCMAKE_INSTALL_RPATH=$ORIGIN/../lib' \
  -DCMAKE_INSTALL_RPATH_USE_LINK_PATH=OFF \
  -DCMAKE_EXE_LINKER_FLAGS=-Wl,--disable-new-dtags \
  -DCMAKE_SHARED_LINKER_FLAGS=-Wl,--disable-new-dtags \
  -DENABLE_SHARED_LIB=ON \
  -DENABLE_STATIC_LIB=OFF \
  -DINSTALL_UDEV_RULES=OFF &&
cmake --build "$work/build" --parallel 2 &&
DESTDIR="$stage" cmake --install "$work/build"
```

If a command fails, stop and inspect its output. Do not continue to installation. In particular,
a source commit or clean-checkout mismatch must be resolved before giving the build a release label.

The result is under `$stage/opt/quartermaster-hackrf/2026.01.3`. Nothing has been copied into `/opt`
yet. The executable runtime search path is `$ORIGIN/../lib`, so the versioned tools find their own
matching library after the staged directory is copied into its final location. System dependencies,
including libusb and FFTW, continue to come from Debian. Udev-rule installation is disabled explicitly.
These options use the [upstream host build](https://hackrf.readthedocs.io/en/latest/installing_hackrf_software.html)
and [library build definitions](https://github.com/greatscottgadgets/hackrf/blob/v2026.01.3/host/libhackrf/src/CMakeLists.txt).

## Verify the staged tools without opening a radio

These checks inspect the compiled programs and library. Run them against the staged output:

```sh
staged="$stage$prefix"
readelf -d "$staged/bin/hackrf_transfer"
ldd "$staged/bin/hackrf_transfer"
"$staged/bin/hackrf_transfer" -h
python3 - "$staged/lib/libhackrf.so.0" <<'PY'
import ctypes
import sys

library = ctypes.CDLL(sys.argv[1])
library.hackrf_library_release.restype = ctypes.c_char_p
library.hackrf_library_version.restype = ctypes.c_char_p
release = library.hackrf_library_release().decode("ascii")
version = library.hackrf_library_version().decode("ascii")
print("Host library release:", release)
print("Host library API version:", version)
assert release == "2026.01.3", "Unexpected library release"
assert version == "0.9.2", "Unexpected library API version"
PY
```

Confirm that:

- `readelf` shows **RPATH** containing `$ORIGIN/../lib`.
- `ldd` resolves `libhackrf.so.0` to this staged directory's `lib` folder and shows no missing libraries.
- Transfer help advertises `-r` with `-` for stdout, sample-rate selection, receiver gains, RF amplifier
  control and antenna-port power control.
- The metadata check reports host release **2026.01.3** and library API **0.9.2**. These are different
  version schemes and should not be compared as if they were the same number.

For these upstream releases, `hackrf_transfer -h` returns before USB initialization. Do not substitute
`hackrf_info --version` or `hackrf_info -v`: `hackrf_info` has no version-only option in the reviewed
release and proceeds to enumerate and open radios. The two library metadata functions used above
return constant strings without calling USB initialization.
See [transfer argument handling](https://github.com/greatscottgadgets/hackrf/blob/v2026.01.3/host/hackrf-tools/src/hackrf_transfer.c),
[info implementation](https://github.com/greatscottgadgets/hackrf/blob/v2026.01.3/host/hackrf-tools/src/hackrf_info.c)
and [library metadata implementation](https://github.com/greatscottgadgets/hackrf/blob/v2026.01.3/host/libhackrf/src/hackrf.c).

## Optional installation and application selection

Stop and save any recording, close Quartermaster and other SDR applications, and complete the staged
checks before installing. This step requires administrator access and refuses to overwrite an existing
version directory:

```sh
test "$prefix" = /opt/quartermaster-hackrf/2026.01.3 &&
test -x "$staged/bin/hackrf_transfer" &&
sudo test ! -e "$prefix" &&
sudo install -d -m 0755 /opt/quartermaster-hackrf &&
sudo cp -a -- "$staged" "$prefix" &&
sudo chown -R root:root "$prefix"
```

Inspect `ldd "$prefix/bin/hackrf_transfer"` again. It must now resolve `libhackrf.so.0` under the
installed version directory. There is no `ldconfig` step, global library-search change, replacement
of `/usr/bin` tools, or new service. Existing distro USB permissions remain in place. If the application
cannot access the receiver, inspect its normal user/group and udev configuration separately; running
the whole application as root is not the setup procedure.

Quartermaster normally finds tools on its launch environment's `PATH`. A versioned `/opt` directory is
not selected merely by installing it. For a single CardputerZero app launch, with the ordinary app
closed, use:

```sh
env PATH="/opt/quartermaster-hackrf/2026.01.3/bin:$PATH" /usr/share/APPLaunch/bin/quartermaster
```

For the DIY Pi package, its corresponding executable is `/usr/bin/quartermaster`. Desktop or other
ports must use their own application entry point. Changing `PATH` in an SSH shell does not change an
already running launcher or application. For persistent integration, add this prefix to Quartermaster's
own launch environment while preserving its existing arguments, display profile and data location.
Package-owned launch scripts can be replaced by future upgrades.

Returning to the original launch environment selects the original tools again. To stop using HackRF
aircraft reception, select **Settings > Aircraft source > Default (RTL / system)** with recording
stopped. Neither action resets Wi-Fi, monitor-mode, Scout or GPS preferences. The versioned `/opt`
directory can remain installed while unused.

### Optional command links for a normal launcher

If the launcher already searches `/usr/local/bin` before `/usr/bin`, an administrator can instead make
three explicit command links. This selects the new tools for other applications using that same `PATH`
as well. It leaves the distro files and system library installed. Use the single-app launch environment
above when that broader command selection is unsuitable.

The block refuses to replace any existing local path, including a dangling symlink. All three absence
checks happen before any link is created:

```sh
(
  set -e
  prefix=/opt/quartermaster-hackrf/2026.01.3
  for tool in hackrf_transfer hackrf_sweep hackrf_info; do
    test -x "$prefix/bin/$tool"
    sudo test ! -e "/usr/local/bin/$tool"
    sudo test ! -L "/usr/local/bin/$tool"
  done
  for tool in hackrf_transfer hackrf_sweep hackrf_info; do
    sudo ln -s -- "$prefix/bin/$tool" "/usr/local/bin/$tool"
  done
)
```

Reopen Quartermaster after changing command selection. Inspect the selected paths and library resolution
before reception. Creating the `hackrf_info` link does not run it; leave that command for an explicit
hardware inspection with the receiver idle.

To remove only these exact links, use:

```sh
(
  set -e
  prefix=/opt/quartermaster-hackrf/2026.01.3
  for tool in hackrf_transfer hackrf_sweep hackrf_info; do
    link="/usr/local/bin/$tool"
    if [ -L "$link" ] && [ "$(readlink -- "$link")" = "$prefix/bin/$tool" ]; then
      sudo unlink -- "$link"
    fi
  done
)
```

This rollback leaves every other local command and the versioned installation in place. Restart the app
to use the original command selection.

### USB permissions

The build does not install udev rules. Check existing permissions first. Standard Quartermaster installs
already arrange membership in `plugdev` for normal users. `id -nG` shows the current login's groups;
a new login is needed after an administrator changes group membership.

For a receiver confirmed to expose USB identity **1d50:6089**, a narrowly scoped optional rule is:

```text
SUBSYSTEM=="usb", ATTR{idVendor}=="1d50", ATTR{idProduct}=="6089", MODE="0660", GROUP="plugdev"
```

Use it only if the existing rules do not already provide access. An administrator can install it as a
new `/etc/udev/rules.d/70-quartermaster-hackrf.rules`, after checking that this path does not already
exist. Do not overwrite an existing rule or grant access to all USB devices. Reload udev rules and
reconnect the receiver only with recording stopped and SDR applications closed. The rule does not
change any Wi-Fi adapter, Scout GPIO or GPS device permissions. The upstream
[HackRF permission template](https://github.com/greatscottgadgets/hackrf/blob/v2026.01.3/host/libhackrf/53-hackrf.rules.in)
documents the supported USB identities.

## Reception and performance acceptance

Tool compatibility is a prerequisite, not proof that a particular radio receives correctly. Use a
suitable 1090 MHz antenna, enter HRF mode on a PortaPack, and select the receiver serial in Quartermaster.
Test the actual hardware and its power arrangement:

1. Confirm readiness, then open **Radio > Aircraft** and verify valid aircraft appear.
2. Start a short wardrive with GPS locked and the usual Wi-Fi adapters attached. Check that aircraft
   enter the wardrive count while Wi-Fi, Bluetooth, Scout and GPS continue normally.
3. Open and close the aircraft viewer during the drive. The wardrive should retain receiver ownership
   and continue collecting.
4. Use **Stop + save**, wait for the results, and inspect the AIR log when aircraft were admitted.
5. Start and stop another aircraft session. Confirm the USB receiver can be acquired again and the
   application returns normally. Do not start a competing SDR program against an active recording.

The profile receives **2.4 million complex samples per second**, producing **4.8 MB/s** of IQ data,
approximately **4.58 MiB/s**. Quartermaster converts bounded chunks in memory and does not write a
continuous IQ recording. It keeps the RF amplifier and antenna power off and uses the decoder's
`--no-fix` path and existing aircraft admission checks.

Great Scott Gadgets recommends at least **8 MS/s** for HackRF One's ADC and analog-filter behavior.
Consequently this 2.4 MS/s integration is not a claim of maximum sensitivity or immunity to adjacent
signals. Increasing the sample rate alone would make the decoder input incorrect; a higher-rate design
would also require proper filtering and resampling, with additional processing and USB cost.
See [sampling-rate guidance](https://hackrf.readthedocs.io/en/latest/sampling_rate.html).

On a CardputerZero or Pi Zero 2 W, compare reception, saved wardrive performance, GPS freshness and
display/audio responsiveness with and without the optional receiver. Keep the regular scanning settings
unchanged for that comparison. Software tests and a host-tools build cannot establish RF sensitivity,
shared-USB reliability or battery performance. See [Aircraft and LoRa](aircraft-and-lora.md) for receiver
selection, ownership, logging and supported-host boundaries.
