#!/usr/bin/env bash
# setup_hydra_rf.sh — Enable/disable PINGEQUA Hydra RF (424/824/924) overlay on CardputerZero.
#
# Usage:
#   setup_hydra_rf.sh --enable [424|824|924] [--cs2-gpiospi] [--no-reboot|--reboot]
#   setup_hydra_rf.sh --disable [--no-reboot|--reboot]
#   setup_hydra_rf.sh --status
#
# Interlock with Scout Cap v1.0 (Wing A):
#   - --enable stops active scout_sync2w bridges and comments out dtoverlay=rpi-fw-uart
#     (with a reversible marker) so BCM7 is free for CC1101 GDO0.
#   - --disable removes the Hydra RF managed block and restores every commented
#     dtoverlay=rpi-fw-uart line verbatim so Scout Cap GNSS + SYNC-2W recover cleanly.
#   - Repeated --enable or --disable invocations are strictly idempotent.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

OVERLAY_NAME="hydra-rf-cardputerzero"
MANAGED_BEGIN="# >>> RASPYJACK HYDRA RF MANAGED BLOCK >>>"
MANAGED_END="# <<< RASPYJACK HYDRA RF MANAGED BLOCK <<<"
RFU_MARKER="# [HYDRA_RF_DISABLED] "

DTS_PATH="${RJ_DTS_PATH:-${REPO_ROOT}/EXTENSIONS/hydra_rf/${OVERLAY_NAME}.dts}"
DTC_BIN="${RJ_DTC_BIN:-dtc}"
GUI_CONF="${RJ_GUI_CONF:-/root/Raspyjack/gui_conf.json}"
STATE_DIR="${RJ_STATE_DIR:-/var/lib/raspyjack/hydra_rf}"
DT_ROOT="${RJ_DT_ROOT:-/proc/device-tree}"
SKIP_SYSTEMCTL="${RJ_SKIP_SYSTEMCTL:-0}"
PROC_ROOT="${RJ_PROC_ROOT:-/proc}"
SYNC2W_PID_FILE="${RJ_SYNC2W_PID_FILE:-/run/scout_sync2w.pid}"
SYNC2W_PTY_PATH="${RJ_SYNC2W_PTY_PATH:-/run/ttySCOUT0}"

TMP_CLEANUP_FILES=()
cleanup_tmp_files() {
    local f
    for f in ${TMP_CLEANUP_FILES[@]+"${TMP_CLEANUP_FILES[@]}"}; do
        if [[ -n "${f}" && -e "${f}" ]]; then
            rm -f "${f}" 2>/dev/null || true
        fi
    done
}
trap cleanup_tmp_files EXIT

resolve_boot_config() {
    if [[ -n "${RJ_BOOT_CONFIG:-}" ]]; then
        printf '%s\n' "${RJ_BOOT_CONFIG}"
        return 0
    fi
    if [[ -f "/boot/firmware/config.txt" ]]; then
        printf '%s\n' "/boot/firmware/config.txt"
    elif [[ -f "/boot/config.txt" ]]; then
        printf '%s\n' "/boot/config.txt"
    else
        printf '%s\n' "/boot/firmware/config.txt"
    fi
}

resolve_overlays_dir() {
    if [[ -n "${RJ_OVERLAYS_DIR:-}" ]]; then
        printf '%s\n' "${RJ_OVERLAYS_DIR}"
        return 0
    fi
    if [[ -d "/boot/firmware/overlays" ]]; then
        printf '%s\n' "/boot/firmware/overlays"
    elif [[ -d "/boot/overlays" ]]; then
        printf '%s\n' "/boot/overlays"
    else
        printf '%s\n' "/boot/firmware/overlays"
    fi
}

usage() {
    cat <<'EOF'
Usage:
  setup_hydra_rf.sh --enable [424|824|924] [--cs2-gpiospi] [--no-reboot|--reboot]
  setup_hydra_rf.sh --disable [--no-reboot|--reboot]
  setup_hydra_rf.sh --status
EOF
}

compile_overlay() {
    local overlays_dir="$1"
    local use_gpiospi="$2"
    local dtbo_out="${overlays_dir}/${OVERLAY_NAME}.dtbo"

    if [[ ! -f "${DTS_PATH}" ]]; then
        echo "ERROR: DTS source not found: ${DTS_PATH}" >&2
        return 1
    fi

    mkdir -p "${overlays_dir}"

    if ! command -v "${DTC_BIN}" >/dev/null 2>&1; then
        echo "ERROR: '${DTC_BIN}' not found. Install device-tree-compiler first." >&2
        return 1
    fi

    local src_dts="${DTS_PATH}"
    local tmp_dts=""
    local target_variant="gpio22"
    if [[ "${use_gpiospi}" == "1" ]]; then
        if [[ ! -e "${DT_ROOT}/__symbols__/gpiospi" && "${RJ_FORCE_GPIOSPI:-0}" != "1" ]]; then
            echo "WARN: ${DT_ROOT}/__symbols__/gpiospi not exported; keeping native <&gpio 22 1>." >&2
        else
            tmp_dts="$(mktemp)"
            TMP_CLEANUP_FILES+=("${tmp_dts}")
            sed 's/<&gpio 22 1>/<\&gpiospi 0 1>/g' "${DTS_PATH}" > "${tmp_dts}"
            src_dts="${tmp_dts}"
            target_variant="gpiospi"
        fi
    fi

    mkdir -p "${STATE_DIR}"
    local variant_file="${STATE_DIR}/dtbo.variant"
    local cur_variant=""
    if [[ -f "${variant_file}" ]]; then
        cur_variant="$(cat "${variant_file}" 2>/dev/null || true)"
    fi

    # Recompile when missing, DTS is newer, or CS2 variant (gpio22 vs gpiospi) changed.
    if [[ ! -f "${dtbo_out}" || "${DTS_PATH}" -nt "${dtbo_out}" || "${cur_variant}" != "${target_variant}" ]]; then
        local tmp_dtbo="${dtbo_out}.tmp.$$"
        if ! "${DTC_BIN}" -@ -I dts -O dtb -o "${tmp_dtbo}" "${src_dts}"; then
            rm -f "${tmp_dtbo}" "${tmp_dts}"
            echo "ERROR: failed to compile ${src_dts}" >&2
            return 1
        fi
        mv -f "${tmp_dtbo}" "${dtbo_out}"
        printf '%s\n' "${target_variant}" > "${variant_file}"
    fi
    if [[ -n "${tmp_dts}" ]]; then
        rm -f "${tmp_dts}"
    fi
    return 0
}

stop_scout_sync2w_if_active() {
    if [[ "${SKIP_SYSTEMCTL}" != "1" ]] && command -v systemctl >/dev/null 2>&1; then
        for svc in scout-sync2w scout_sync2w; do
            if systemctl is-active --quiet "${svc}" 2>/dev/null; then
                systemctl stop "${svc}" || true
            fi
        done
    fi
    if [[ "${SKIP_SYSTEMCTL}" == "1" && -z "${RJ_PROC_ROOT:-}" && -z "${RJ_SYNC2W_PID_FILE:-}" ]]; then
        return 0
    fi
    python3 - "${PROC_ROOT}" "${SYNC2W_PID_FILE}" "${SYNC2W_PTY_PATH}" <<'PY'
import os, signal, stat, sys, time

proc_root, pid_file, pty_path = sys.argv[1:4]
skip_pids = {os.getpid(), os.getppid()}

def is_zombie(pid: int) -> bool:
    try:
        raw = open(os.path.join(proc_root, str(pid), "stat"), "r", encoding="ascii", errors="replace").read()
    except OSError:
        return False
    rp = raw.rfind(")")
    if rp < 0:
        return False
    tail = raw[rp + 1:].lstrip()
    return bool(tail) and tail[0] == "Z"

def is_sync2w_proc(pid: int) -> bool:
    if pid <= 1 or pid in skip_pids or is_zombie(pid):
        return False
    try:
        raw = open(os.path.join(proc_root, str(pid), "cmdline"), "rb").read()
    except OSError:
        return False
    if not raw:
        return False
    argv = [p.decode("utf-8", errors="replace") for p in raw.split(b"\x00") if p]
    if not argv:
        return False
    exe = os.path.basename(argv[0])
    if exe == "sync2w_fast":
        return True
    if exe.startswith("python"):
        return any(os.path.basename(a) == "scout_sync2w.py" for a in argv[1:])
    return False

targets = set()
if os.path.isfile(pid_file) and not os.path.islink(pid_file):
    try:
        txt = open(pid_file, "r", encoding="ascii", errors="replace").read().strip()
        if txt.isdigit():
            p = int(txt)
            if 1 < p <= 4194304 and is_sync2w_proc(p):
                targets.add(p)
    except OSError:
        pass

if os.path.isdir(proc_root):
    try:
        for name in os.listdir(proc_root):
            if name.isdigit():
                p = int(name)
                if is_sync2w_proc(p):
                    targets.add(p)
    except OSError:
        pass

for pid in sorted(targets):
    try:
        os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        pass

if targets:
    deadline = time.monotonic() + 3.0
    remaining = set(targets)
    while remaining and time.monotonic() < deadline:
        for pid in list(remaining):
            if not is_sync2w_proc(pid):
                remaining.discard(pid)
                continue
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                remaining.discard(pid)
            except OSError:
                pass
        if remaining:
            time.sleep(0.05)
    for pid in sorted(remaining):
        if is_sync2w_proc(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, OSError):
                pass

if os.path.isfile(pid_file) and not os.path.islink(pid_file):
    try:
        txt = open(pid_file, "r", encoding="ascii", errors="replace").read().strip()
        if txt.isdigit() and int(txt) in targets:
            os.unlink(pid_file)
    except OSError:
        pass

if os.path.islink(pty_path):
    try:
        target = os.readlink(pty_path)
        alive = False
        try:
            alive = stat.S_ISCHR(os.stat(pty_path).st_mode)
        except OSError:
            alive = False
        if not alive and target.startswith("/dev/pts/"):
            os.unlink(pty_path)
    except OSError:
        pass
PY
}

rebuild_cc1101_tx_if_stale() {
    local tx_src="${REPO_ROOT}/scripts/cc1101_tx.c"
    local tx_bin="${REPO_ROOT}/scripts/cc1101_tx"
    if [[ ! -f "${tx_src}" || ! -f "${tx_bin}" ]]; then
        return 0
    fi
    if [[ "${tx_src}" -nt "${tx_bin}" ]]; then
        local cc_bin=""
        if command -v gcc >/dev/null 2>&1; then
            cc_bin="gcc"
        elif command -v cc >/dev/null 2>&1; then
            cc_bin="cc"
        fi
        if [[ -n "${cc_bin}" ]] && command -v pkg-config >/dev/null 2>&1 && pkg-config --exists libgpiod 2>/dev/null; then
            local tmp_bin="${tx_bin}.tmp.$$"
            # shellcheck disable=SC2046
            if "${cc_bin}" -O2 -o "${tmp_bin}" "${tx_src}" $(pkg-config --cflags --libs libgpiod) -lrt 2>/dev/null; then
                mv -f "${tmp_bin}" "${tx_bin}"
            else
                rm -f "${tmp_bin}"
                echo "WARN: failed to rebuild stale ${tx_bin}; recompile scripts/cc1101_tx.c for Hydra GDO0=BCM7 TX." >&2
            fi
        else
            echo "WARN: ${tx_bin} is older than ${tx_src}; recompile scripts/cc1101_tx.c before Hydra RAW TX." >&2
        fi
    fi
}

update_gui_conf() {
    local profile="$1"
    local band="$2"
    local topology="$3"
    python3 - "${GUI_CONF}" "${profile}" "${band}" "${topology}" <<'PY'
import json, os, sys, tempfile

conf_path, profile, band_str, topology = sys.argv[1:5]
band = int(band_str)
if os.path.islink(conf_path):
    print(f"ERROR: refusing to overwrite symlink gui_conf: {conf_path}", file=sys.stderr)
    sys.exit(1)

data = {}
if os.path.exists(conf_path):
    try:
        with open(conf_path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
    except Exception as exc:
        print(f"ERROR: refusing to overwrite unreadable/corrupt {conf_path}: {exc}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(loaded, dict):
        print(f"ERROR: refusing to overwrite non-object JSON in {conf_path}", file=sys.stderr)
        sys.exit(1)
    data = loaded

data["RF_HAT"] = {
    "profile": profile,
    "band": band,
    "topology": topology,
}

parent = os.path.dirname(os.path.abspath(conf_path))
os.makedirs(parent, exist_ok=True)
orig_mode = 0o644
if os.path.exists(conf_path):
    try:
        orig_mode = os.stat(conf_path).st_mode & 0o777
    except OSError:
        orig_mode = 0o644
fd, tmp_path = tempfile.mkstemp(prefix=".gui_conf.", dir=parent)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=4)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp_path, orig_mode)
    os.replace(tmp_path, conf_path)
finally:
    if os.path.exists(tmp_path):
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
PY
}

patch_config_enable() {
    local cfg="$1"
    if [[ ! -f "${cfg}" || -L "${cfg}" ]]; then
        echo "ERROR: boot config missing or symlink: ${cfg}" >&2
        return 1
    fi

    mkdir -p "${STATE_DIR}"
    local bak="${STATE_DIR}/config.txt.pre-hydra.bak"
    if [[ ! -f "${bak}" ]]; then
        cp -p "${cfg}" "${bak}"
    fi

    python3 - "${cfg}" "${MANAGED_BEGIN}" "${MANAGED_END}" "${RFU_MARKER}" "${OVERLAY_NAME}" <<'PY'
import os, re, sys, tempfile

cfg_path, begin_mark, end_mark, rfu_marker, overlay_name = sys.argv[1:6]
with open(cfg_path, "r", encoding="utf-8") as fh:
    orig_lines = fh.read().splitlines(keepends=True)

# Fail-closed validation: managed block markers must be strictly paired.
in_block = False
for idx, line in enumerate(orig_lines, 1):
    s = line.strip()
    if s == begin_mark:
        if in_block:
            print(f"ERROR: nested {begin_mark} at line {idx} in {cfg_path}", file=sys.stderr)
            sys.exit(1)
        in_block = True
    elif s == end_mark:
        if not in_block:
            print(f"ERROR: unmatched {end_mark} at line {idx} in {cfg_path}", file=sys.stderr)
            sys.exit(1)
        in_block = False
if in_block:
    print(f"ERROR: unclosed {begin_mark} in {cfg_path}; refusing to modify", file=sys.stderr)
    sys.exit(1)

bt_uart_re = re.compile(r"^\s*dtoverlay\s*=\s*(disable-bt|miniuart-bt)\b")
for idx, line in enumerate(orig_lines, 1):
    m = bt_uart_re.match(line)
    if m:
        print(
            f"ERROR: active dtoverlay={m.group(1)} at line {idx} conflicts with Hydra SPI0 CS1=BCM14; disable it first",
            file=sys.stderr,
        )
        sys.exit(1)

cleaned = []
in_block = False
rfu_re = re.compile(r"^\s*dtoverlay\s*=\s*rpi-fw-uart\b")
for line in orig_lines:
    stripped = line.strip()
    if stripped == begin_mark:
        in_block = True
        continue
    if stripped == end_mark:
        in_block = False
        continue
    if in_block:
        continue
    if rfu_re.match(line):
        cleaned.append(rfu_marker + line)
    else:
        cleaned.append(line)

if cleaned and not cleaned[-1].endswith("\n"):
    cleaned[-1] = cleaned[-1] + "\n"

block = [
    f"{begin_mark}\n",
    "[all]\n",
    f"dtoverlay={overlay_name}\n",
    f"{end_mark}\n",
]
out_text = "".join(cleaned + block)

parent = os.path.dirname(os.path.abspath(cfg_path))
orig_mode = os.stat(cfg_path).st_mode & 0o777
fd, tmp_path = tempfile.mkstemp(prefix=".config.txt.", dir=parent)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(out_text)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp_path, orig_mode)
    os.replace(tmp_path, cfg_path)
finally:
    if os.path.exists(tmp_path):
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
PY
}

patch_config_disable() {
    local cfg="$1"
    if [[ ! -f "${cfg}" || -L "${cfg}" ]]; then
        echo "ERROR: boot config missing or symlink: ${cfg}" >&2
        return 1
    fi

    python3 - "${cfg}" "${MANAGED_BEGIN}" "${MANAGED_END}" "${RFU_MARKER}" <<'PY'
import os, sys, tempfile

cfg_path, begin_mark, end_mark, rfu_marker = sys.argv[1:5]
with open(cfg_path, "r", encoding="utf-8") as fh:
    orig_lines = fh.read().splitlines(keepends=True)

in_block = False
for idx, line in enumerate(orig_lines, 1):
    s = line.strip()
    if s == begin_mark:
        if in_block:
            print(f"ERROR: nested {begin_mark} at line {idx} in {cfg_path}", file=sys.stderr)
            sys.exit(1)
        in_block = True
    elif s == end_mark:
        if not in_block:
            print(f"ERROR: unmatched {end_mark} at line {idx} in {cfg_path}", file=sys.stderr)
            sys.exit(1)
        in_block = False
if in_block:
    print(f"ERROR: unclosed {begin_mark} in {cfg_path}; refusing to modify", file=sys.stderr)
    sys.exit(1)

restored = []
in_block = False
for line in orig_lines:
    stripped = line.strip()
    if stripped == begin_mark:
        in_block = True
        continue
    if stripped == end_mark:
        in_block = False
        continue
    if in_block:
        continue
    if line.startswith(rfu_marker):
        restored.append(line[len(rfu_marker):])
    else:
        restored.append(line)

out_text = "".join(restored)
parent = os.path.dirname(os.path.abspath(cfg_path))
orig_mode = os.stat(cfg_path).st_mode & 0o777
fd, tmp_path = tempfile.mkstemp(prefix=".config.txt.", dir=parent)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(out_text)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp_path, orig_mode)
    os.replace(tmp_path, cfg_path)
finally:
    if os.path.exists(tmp_path):
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
PY
}

show_status() {
    local cfg="$1"
    local overlays_dir="$2"
    local enabled="no"
    if [[ -f "${cfg}" ]] && grep -Fq "dtoverlay=${OVERLAY_NAME}" "${cfg}"; then
        enabled="yes"
    fi
    local dtbo_present="no"
    if [[ -f "${overlays_dir}/${OVERLAY_NAME}.dtbo" ]]; then
        dtbo_present="yes"
    fi
    local cs1_gpio="unknown"
    cs1_gpio="$(python3 - "${DT_ROOT}" "${REPO_ROOT}" <<'PY' 2>/dev/null || echo "unknown"
import sys
sys.path.insert(0, sys.argv[2])
try:
    from payloads._cc1101_driver import read_spi0_cs1_gpio
    val = read_spi0_cs1_gpio(sys.argv[1])
    print("none" if val is None else str(val))
except Exception:
    print("unknown")
PY
)"
    echo "config=${cfg}"
    echo "overlay_configured=${enabled}"
    echo "dtbo_present=${dtbo_present}"
    echo "dt_spi0_cs1_gpio=${cs1_gpio}"
    echo "gui_conf=${GUI_CONF}"
}

ACTION=""
BAND="424"
USE_GPIOSPI="0"
DO_REBOOT="0"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --enable)
            ACTION="enable"
            if [[ $# -ge 2 && "$2" != --* ]]; then
                BAND="$2"
                shift
            fi
            ;;
        --disable)
            ACTION="disable"
            ;;
        --status)
            ACTION="status"
            ;;
        --cs2-gpiospi)
            USE_GPIOSPI="1"
            ;;
        --reboot)
            DO_REBOOT="1"
            ;;
        --no-reboot)
            DO_REBOOT="0"
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "ERROR: unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

if [[ -z "${ACTION}" ]]; then
    usage >&2
    exit 2
fi

BOOT_CONFIG="$(resolve_boot_config)"
OVERLAYS_DIR="$(resolve_overlays_dir)"

case "${ACTION}" in
    status)
        show_status "${BOOT_CONFIG}" "${OVERLAYS_DIR}"
        ;;
    enable)
        case "${BAND}" in
            424|824|924) ;;
            *)
                echo "ERROR: invalid Hydra RF band '${BAND}' (expected 424, 824, or 924)" >&2
                exit 2
                ;;
        esac
        compile_overlay "${OVERLAYS_DIR}" "${USE_GPIOSPI}"
        stop_scout_sync2w_if_active
        rebuild_cc1101_tx_if_stale
        patch_config_enable "${BOOT_CONFIG}"
        update_gui_conf "hydra_${BAND}" "${BAND}" "hydra_rf"
        echo "Hydra RF ${BAND} enabled in ${BOOT_CONFIG} (reboot required to activate overlay)."
        if [[ "${DO_REBOOT}" == "1" && "${SKIP_SYSTEMCTL}" != "1" ]]; then
            systemctl reboot
        fi
        ;;
    disable)
        patch_config_disable "${BOOT_CONFIG}"
        update_gui_conf "default" "433" "default"
        echo "Hydra RF overlay removed from ${BOOT_CONFIG}; default topology restored (reboot required)."
        if [[ "${DO_REBOOT}" == "1" && "${SKIP_SYSTEMCTL}" != "1" ]]; then
            systemctl reboot
        fi
        ;;
esac
