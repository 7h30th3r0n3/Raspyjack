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
  mkdir -p "$(dirname "$file")" && printf '%b' "$2" > "$file" || {
    echo "set_webui_mode: cannot write $file (are you root?)" >&2
    exit 1
  }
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

# Only touch units that exist (e.g. Caddy may not be installed).
unit_exists() {
  "$SYSTEMCTL" cat "$1" >/dev/null 2>&1
}

EXISTING_UNITS=()
for unit in "${MANAGED_UNITS[@]}"; do
  if unit_exists "$unit.service"; then
    EXISTING_UNITS+=("$unit")
  fi
done

# Stop dependents before the device server: when this script runs from the WebUI's
# own terminal (inside raspyjack-device's cgroup), stopping the device server last
# means it cannot kill the script halfway through.
REVERSED_UNITS=()
for ((i=${#EXISTING_UNITS[@]}-1; i>=0; i--)); do
  REVERSED_UNITS+=("${EXISTING_UNITS[$i]}")
done

# with-app needs raspyjack.service to follow. The .deb install runs the app from
# APPLaunch without systemd, so there is nothing to bind the services to.
if [ "$MODE" = "with-app" ] && ! unit_exists "$APP_UNIT"; then
  echo "set_webui_mode: $APP_UNIT not found (APPLaunch/.deb install); 'with-app' needs the systemd install, using 'always'." >&2
  MODE="always"
fi

case "$MODE" in
  always)
    remove_all_dropins
    ctl daemon-reload
    for unit in "${EXISTING_UNITS[@]}"; do
      ctl enable --now "$unit.service"
    done
    ;;
  off)
    remove_all_dropins
    ctl daemon-reload
    for unit in "${REVERSED_UNITS[@]}"; do
      ctl disable --now "$unit.service"
    done
    ;;
  with-app)
    wants=""
    for unit in "${EXISTING_UNITS[@]}"; do
      write_dropin "$unit.service" "[Unit]\nPartOf=$APP_UNIT\nBindsTo=$APP_UNIT\nAfter=$APP_UNIT\n"
      wants="$wants $unit.service"
    done
    write_dropin "$APP_UNIT" "[Unit]\nWants=${wants# }\n"
    ctl daemon-reload
    for unit in "${EXISTING_UNITS[@]}"; do
      ctl disable "$unit.service"
    done
    # Services must follow the app: start them if it is running, stop them if it is not.
    if "$SYSTEMCTL" is-active --quiet "$APP_UNIT" 2>/dev/null; then
      for unit in "${EXISTING_UNITS[@]}"; do
        ctl start "$unit.service"
      done
    else
      for unit in "${REVERSED_UNITS[@]}"; do
        ctl stop "$unit.service"
      done
    fi
    ;;
esac

echo "WebUI services mode: $MODE"
