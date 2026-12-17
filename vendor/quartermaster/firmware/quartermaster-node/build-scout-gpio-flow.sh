#!/bin/sh
# Explicit experimental record-flow build. No flash or release packaging.
set -eu
cd "$(dirname "$0")"
unset IDF_TARGET
# The reviewed image also depends on CMake's generated archive/link order.
if [ "$(cmake --version | sed -n '1p')" != 'cmake version 4.0.3' ]; then
    echo 'Scout GPIO requires the reviewed CMake 4.0.3 build tool.' >&2
    exit 1
fi
# The reviewed image embeds the numeric SDK spelling used by packaged IDF.
# IDF's supported version.txt input takes precedence over a Git tag's "v" prefix.
# Keep existing SDK files untouched; an isolated Git checkout needs a temporary override.
case "$(idf.py --version)" in
    'ESP-IDF 5.5.5'|'ESP-IDF v5.5.5') ;;
    *) echo 'Scout GPIO requires the reviewed ESP-IDF 5.5.5 toolchain.' >&2; exit 1 ;;
esac
sdk=$(cd "${IDF_PATH:?IDF_PATH is required}" && pwd -P)
export IDF_COMPONENT_MANAGER=0
version_file="$sdk/version.txt"
compat_dir="$sdk/components/__pio_env"
state=
created=0
compat_created=0
valid_component() {
    component_dir=$1
    for name in CMakeLists.txt __dummy.c __dummy.cpp __dummy.S; do
        [ -f "$component_dir/$name" ] && [ ! -L "$component_dir/$name" ] || return 1
    done
    cmp -s "$state/component-expected" "$component_dir/CMakeLists.txt" || return 1
    for name in __dummy.c __dummy.cpp __dummy.S; do
        [ ! -s "$component_dir/$name" ] || return 1
    done
    for entry in "$component_dir"/* "$component_dir"/.[!.]* "$component_dir"/..?*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        case "${entry##*/}" in CMakeLists.txt|__dummy.c|__dummy.cpp|__dummy.S) ;; *) return 1 ;; esac
    done
}
cleanup_version() {
    result=$?
    trap - 0
    keep_component=0
    if [ "$compat_created" -eq 1 ]; then
        if [ -L "$compat_dir" ] && [ "$(readlink "$compat_dir")" = "$state/__pio_env" ] &&
                valid_component "$compat_dir"; then
            rm "$compat_dir"
        else
            echo 'SDK compatibility component changed during the build; leaving it untouched.' >&2
            keep_component=1
            result=1
        fi
    fi
    if [ "$created" -eq 1 ]; then
        if [ ! -L "$version_file" ] && [ "$version_file" -ef "$state/created" ] &&
                cmp -s "$state/expected" "$version_file"; then
            rm "$version_file"
        else
            echo 'SDK version.txt changed during the build; leaving it untouched.' >&2
            result=1
        fi
    fi
    if [ -n "$state" ]; then
        rm -f "$state/created" "$state/expected" "$state/component-expected"
        if [ "$keep_component" -eq 0 ]; then
            rm -f "$state/__pio_env/CMakeLists.txt" "$state/__pio_env/__dummy.c" \
                "$state/__pio_env/__dummy.cpp" "$state/__pio_env/__dummy.S"
            rmdir "$state/__pio_env"
            rmdir "$state"
        fi
    fi
    exit "$result"
}
state=$(mktemp -d "$sdk/.quartermaster-scout-version.XXXXXX")
trap cleanup_version 0
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir "$state/__pio_env"
# Preserve the original SDK's empty first component so dependency expansion keeps
# the reviewed archive order. It contributes no runtime code or data.
printf '%s\r\n' '# Warning! Do not delete this auto-generated file.' \
    'file(GLOB component_sources *.c* *.S)' \
    'idf_component_register(SRCS ${component_sources})' > "$state/component-expected"
cp "$state/component-expected" "$state/__pio_env/CMakeLists.txt"
for name in __dummy.c __dummy.cpp __dummy.S; do
    : > "$state/__pio_env/$name"
done
if [ -e "$compat_dir" ] || [ -L "$compat_dir" ]; then
    if [ -L "$compat_dir" ] || [ ! -d "$compat_dir" ] || ! valid_component "$compat_dir"; then
        echo 'SDK compatibility component differs from the reviewed input; leaving it untouched.' >&2
        exit 1
    fi
else
    # Atomic creation refuses an existing entry. Never overwrite an SDK component.
    ln -sT "$state/__pio_env" "$compat_dir"
    compat_created=1
fi
if [ -e "$version_file" ] || [ -L "$version_file" ]; then
    if [ -L "$version_file" ] || [ ! -f "$version_file" ] ||
            [ "$(tr -d '\r' < "$version_file")" != '5.5.5' ]; then
        echo 'SDK version.txt is not the reviewed numeric 5.5.5 input; leaving it untouched.' >&2
        exit 1
    fi
else
    printf '%s\n' '5.5.5' > "$state/expected"
    cp "$state/expected" "$state/created"
    # A concurrent creator wins: never overwrite a file that appeared after the check.
    ln -T "$state/created" "$version_file"
    created=1
fi
dir=build-scout-gpio-flow-c5
idf.py -B "$dir" -D SDKCONFIG="$dir/sdkconfig" \
    -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.defaults.esp32c5;sdkconfig.defaults.scout-gpio-flow' \
    set-target esp32c5
idf.py -B "$dir" build
idf.py -B "$dir" merge-bin -o quartermaster-node-merged.bin
python ../../tools/check_scout_gpio_build.py --flow "$dir"
