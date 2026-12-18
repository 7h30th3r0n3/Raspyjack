#!/bin/sh
# Offline, opt-in slow polling bench image. No flash or release packaging.
set -eu
cd "$(dirname "$0")"
unset IDF_TARGET
dir=build-scout-gpio-bench-c5
idf.py -B "$dir" -D SDKCONFIG="$dir/sdkconfig" \
    -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.defaults.esp32c5;sdkconfig.defaults.scout-gpio-bench' \
    set-target esp32c5
idf.py -B "$dir" build
idf.py -B "$dir" merge-bin -o quartermaster-node-merged.bin
python ../../tools/check_scout_gpio_build.py --bench "$dir"
