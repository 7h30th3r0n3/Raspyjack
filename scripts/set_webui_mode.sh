#!/bin/bash
# Apply the WebUI services mode (WEBUI_MODE in gui_conf.json).
#
# Usage: set_webui_mode.sh [always|with-app|off]
#   always    WebUI, device server and Caddy start at boot and stay up (default)
#   with-app  they are started and stopped together with raspyjack.service
#   off       they never start
# Without an argument the mode is read from gui_conf.json.
#
# RJ_SYSTEMCTL, RJ_SYSTEMD_DIR, RJ_GUI_CONF, RJ_APP_DIR and RJ_PYTHON exist so
# the script can be tested without touching the real systemd.

set -u

SYSTEMCTL="${RJ_SYSTEMCTL:-systemctl}"
SYSTEMD_DIR="${RJ_SYSTEMD_DIR:-/etc/systemd/system}"
GUI_CONF="${RJ_GUI_CONF:-/root/Raspyjack/gui_conf.json}"
APP_DIR="${RJ_APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
PYTHON="${RJ_PYTHON:-python3}"
APP_UNIT="raspyjack.service"
MANAGED_UNITS=(raspyjack-device raspyjack-webui caddy raspyjack-caddy-autoconfig)

if [ $# -ge 1 ]; then
  MODE="$1"
else
  MODE="$("$PYTHON" "$APP_DIR/webui_mode.py" "$GUI_CONF" 2>/dev/null || echo always)"
fi

case "$MODE" in
  always|with-app|off) ;;
  *)
    echo "set_webui_mode: invalid mode '$MODE' (expected always, with-app or off)" >&2
    exit 2
    ;;
esac

dropin_file() {
  echo "$SYSTEMD_DIR/$1.d/mode.conf"
}

remove_dropin() {
  local file
  file="$(dropin_file "$1")"
  rm -f "$file"
  rmdir "$(dirname "$file")" 2>/dev/null || true
}

write_dropin() {
  local file
  file="$(dropin_file "$1")"
  mkdir -p "$(dirname "$file")"
  printf '%b' "$2" > "$file"
}

# Every systemctl call tolerates failure: a unit may be missing (e.g. Caddy not installed).
ctl() {
  "$SYSTEMCTL" "$@" >/dev/null 2>&1 || true
}

remove_all_dropins() {
  remove_dropin "$APP_UNIT"
  for unit in "${MANAGED_UNITS[@]}"; do
    remove_dropin "$unit.service"
  done
}

case "$MODE" in
  always)
    remove_all_dropins
    ctl daemon-reload
    for unit in "${MANAGED_UNITS[@]}"; do
      ctl enable --now "$unit.service"
    done
    ;;
  off)
    remove_all_dropins
    ctl daemon-reload
    for unit in "${MANAGED_UNITS[@]}"; do
      ctl disable --now "$unit.service"
    done
    ;;
  with-app)
    wants=""
    for unit in "${MANAGED_UNITS[@]}"; do
      write_dropin "$unit.service" "[Unit]\nPartOf=$APP_UNIT\n"
      wants="$wants $unit.service"
    done
    write_dropin "$APP_UNIT" "[Unit]\nWants=${wants# }\n"
    ctl daemon-reload
    for unit in "${MANAGED_UNITS[@]}"; do
      ctl disable "$unit.service"
    done
    # Services must follow the app: start them if it is running, stop them if it is not.
    if "$SYSTEMCTL" is-active --quiet "$APP_UNIT" 2>/dev/null; then
      action=start
    else
      action=stop
    fi
    for unit in "${MANAGED_UNITS[@]}"; do
      ctl "$action" "$unit.service"
    done
    ;;
esac

echo "WebUI services mode: $MODE"
