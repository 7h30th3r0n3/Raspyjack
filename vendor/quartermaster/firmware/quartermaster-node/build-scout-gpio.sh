#!/bin/sh
# Disarmed experimental offline build. Never flashes or updates release manifests.
set -eu
cd "$(dirname "$0")"
unset IDF_TARGET
dir=build-scout-gpio-c5
idf.py -B "$dir" -D SDKCONFIG="$dir/sdkconfig" \
    -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.defaults.esp32c5;sdkconfig.defaults.scout-gpio' \
    set-target esp32c5
idf.py -B "$dir" build
idf.py -B "$dir" merge-bin -o quartermaster-node-merged.bin
python ../../tools/check_scout_gpio_build.py "$dir"
