#!/bin/sh

set -eu
umask 077

state_dir=${XDG_STATE_HOME:-${HOME:?Set HOME to a writable directory}/.local/state}/quartermaster-r36max
mkdir -p "$state_dir"
log="$state_dir/launch.log"
printf 'Quartermaster launch log: %s\n' "$log"
exec >"$log" 2>&1

ports=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for bundle in "$ports/quartermaster-r36max" "$ports/../ports/quartermaster-r36max" \
    /storage/roms/ports/quartermaster-r36max; do
    if [ -f "$bundle/quartermaster/__main__.py" ]; then
        break
    fi
done
if [ ! -f "$bundle/quartermaster/__main__.py" ]; then
    printf 'Install the quartermaster-r36max folder alongside this launcher or in the firmware Ports folder.\n' >&2
    exit 1
fi

python=${QUARTERMASTER_PYTHON:-python3}
if ! command -v "$python" >/dev/null 2>&1; then
    printf 'Quartermaster requires Python 3.11 or newer. Could not find %s.\n' "$python" >&2
    exit 1
fi

if [ -d "$bundle/vendor" ]; then
    export PYTHONPATH="$bundle/vendor${PYTHONPATH:+:$PYTHONPATH}"
fi
if [ -z "${QUARTERMASTER_USB_GPS_SERIAL:-}" ] && [ -r "$bundle/usb-gps-serial" ]; then
    IFS= read -r QUARTERMASTER_USB_GPS_SERIAL < "$bundle/usb-gps-serial" || :
    export QUARTERMASTER_USB_GPS_SERIAL
fi
if [ -z "${PYSDL2_DLL_PATH:-}" ] && [ -r /usr/lib/libSDL2-2.0.so.0 ]; then
    export PYSDL2_DLL_PATH=/usr/lib
fi
if [ -z "${SDL_GAMECONTROLLERCONFIG_FILE:-}" ]; then
    for mapping in /usr/config/SDL-GameControllerDB/gamecontrollerdb.txt \
        "$ports/../ports/PortMaster/gamecontrollerdb.txt" "$ports/PortMaster/gamecontrollerdb.txt" \
        /storage/roms/ports/PortMaster/gamecontrollerdb.txt /opt/inttools/gamecontrollerdb.txt \
        /usr/share/SDL2/gamecontrollerdb.txt /usr/share/sdl2/gamecontrollerdb.txt \
        /usr/share/gamecontrollerdb/gamecontrollerdb.txt; do
        if [ -r "$mapping" ]; then
            export SDL_GAMECONTROLLERCONFIG_FILE="$mapping"
            break
        fi
    done
fi

cd "$bundle"
"$python" -B - <<'PY'
import importlib
import sys

if sys.version_info < (3, 11):
    sys.exit(f"Quartermaster requires Python 3.11 or newer. Found {sys.version.split()[0]}.")

failed = False
for package, module in (("Pillow", "PIL.Image"), ("pyserial", "serial"), ("PySDL2", "sdl2")):
    try:
        importlib.import_module(module)
    except (ImportError, OSError, RuntimeError) as exc:
        print(f"Cannot load {package}: {exc}", file=sys.stderr)
        failed = True

if failed:
    sys.exit("Install these modules for this Python or use a Quartermaster bundle with matching dependencies.")
PY

# Stock EmuELEC supplies its own arguments when launching a Ports script.
while [ "$#" -gt 0 ]; do
    case "$1" in
        -Pports|--core=*|--emulator=*|--controllers=*) shift ;;
        *) break ;;
    esac
done
exec "$python" -B -m quartermaster --display r36max "$@"
