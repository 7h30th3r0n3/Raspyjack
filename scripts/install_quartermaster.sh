#!/bin/sh
# Build the included Quartermaster source and install it for the selected handheld.
set -eu

usage() {
    echo "Usage: $0 --target pi|cardputer [--build-only DIR] [--repair]" >&2
    exit 2
}

target=
output=
repair=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --target) [ "$#" -ge 2 ] && [ -z "$target" ] || usage
            target=$2; shift 2 ;;
        --build-only) [ "$#" -ge 2 ] && [ -n "$2" ] && [ -z "$output" ] || usage
            output=$2; shift 2 ;;
        --repair) [ "$repair" = 0 ] || usage
            repair=1; shift ;;
        *) usage ;;
    esac
done

case "$target" in
    pi) package=quartermaster-pi; other=quartermaster; launcher=/usr/bin/quartermaster ;;
    cardputer) package=quartermaster; other=quartermaster-pi; launcher=/usr/share/APPLaunch/bin/quartermaster ;;
    *) usage ;;
esac

root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
builder=$root/vendor/quartermaster/tools/build_deb.py
if [ ! -r "$builder" ]; then
    echo "The bundled Quartermaster sources are missing from this RaspyJack installation." >&2
    exit 1
fi
if [ ! -x /usr/bin/python3 ] || [ ! -x /usr/bin/dpkg-deb ]; then
    echo "Building Quartermaster requires Debian's python3 and dpkg packages." >&2
    exit 1
fi
if [ -n "$output" ]; then
    exec /usr/bin/python3 -I "$builder" --target "$target" --out "$output"
fi
if [ "$(id -u)" != 0 ]; then
    echo "Run the Quartermaster installer as root to install its package and radio helper." >&2
    exit 1
fi
guard=$root/scripts/quartermaster_install_guard.py
if [ ! -r "$guard" ]; then
    echo "The Quartermaster setup checks are missing. Update the complete RaspyJack installation." >&2
    exit 1
fi
installed() {
    [ "$(dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null)" = installed ]
}
if installed "$other"; then
    echo "The other Quartermaster hardware package ($other) is installed. Keeping it in place." >&2
    exit 1
fi

# apt reads the finished package as _apt. The directory is searchable after
# the build and stays writable only by its owner until cleanup.
umask 022
scratch=$(mktemp -d /tmp/raspyjack-quartermaster.XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
trap 'exit 1' HUP INT TERM
deb=$(/usr/bin/python3 -I "$builder" --target "$target" --out "$scratch")
if [ ! -f "$deb" ] || [ "$(dpkg-deb -f "$deb" Package)" != "$package" ]; then
    echo "The bundled Quartermaster build did not produce the expected package." >&2
    exit 1
fi
if installed "$package"; then
    current=$(dpkg-query -W -f='${Version}' "$package")
    bundled=$(dpkg-deb -f "$deb" Version)
    if dpkg --compare-versions "$current" ge "$bundled"; then
        if [ "$repair" = 0 ] && [ -x "$launcher" ]; then
            /usr/bin/python3 -I "$guard" check
            echo "Quartermaster $current is already installed."
            exit 0
        fi
        if dpkg --compare-versions "$current" gt "$bundled"; then
            echo "Keeping the newer Quartermaster $current. Reinstall its matching Pi or Cardputer package to repair it." >&2
            exit 1
        fi
    fi
fi
chmod 0755 "$scratch"
chmod 0644 "$deb"
if [ "$repair" = 1 ]; then
    /usr/bin/python3 -I "$guard" before "$scratch/helper-before.json" --repair
else
    /usr/bin/python3 -I "$guard" before "$scratch/helper-before.json"
fi
if ! DEBIAN_FRONTEND=noninteractive /usr/bin/apt-get -y --no-remove --no-install-recommends \
        -o Dpkg::Options::=--force-confold --reinstall install "$deb"; then
    echo "Quartermaster installation failed. Check the Raspberry Pi OS package sources and the apt error above." >&2
    exit 1
fi
if [ ! -x "$launcher" ]; then
    echo "The Quartermaster launcher is missing after package installation." >&2
    exit 1
fi
/usr/bin/python3 -I "$guard" after "$scratch/helper-before.json"
echo "Quartermaster is installed."
