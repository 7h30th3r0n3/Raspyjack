#!/usr/bin/env bash
#
# RaspyJack first-boot provisioning for the CardputerZero store package.
#
# Installs the "heavy" payload tools that can't be plain apt Depends (own repos
# or source builds): kismet, dump1090, PyBoy, Ragnar, Proxmark3. Runs as a
# systemd oneshot created/enabled by the package postinst, AFTER the network is
# up. Idempotent: each tool is skipped once present, failures are retried on the
# next boot, and the service self-disables only when everything is done.
#
# Progress is written to a JSON status file + a log so RaspyJack (and the user)
# can see advancement.
set -u

APP_DIR="/usr/share/APPLaunch/apps/raspyjack"
LEGACY_DIR="/root/Raspyjack"
STATUS_DIR="$LEGACY_DIR/loot/provision"
STATUS="$STATUS_DIR/status.json"
LOG="$STATUS_DIR/provision.log"
DONE_MARKER="/var/lib/raspyjack/provision.done"

mkdir -p "$STATUS_DIR" /var/lib/raspyjack /var/tmp 2>/dev/null || true

# /tmp is a small tmpfs on some images (32 MB on GhostOS); pip downloads like the
# 30 MB PyBoy wheel fail there with "No space left on device".
export TMPDIR=/var/tmp
exec >>"$LOG" 2>&1
echo "==== provision run $(date -Is) ===="

# Ordered list: name|label (fast tools first, proxmark3 last ~15 min)
# proxmark3 is NOT auto-provisioned: its ~30-60 min single-thread source build
# saturates this small device. Install it on demand instead with
# scripts/install_proxmark3.sh (the pm3_* payloads use /opt/proxmark3).
TOOLS=(
  "aptextras|Extra tools (SDR, firmware, media)"
  "kismet|Kismet (WiFi)"
  "pyboy|PyBoy (Game Boy)"
  "ragnar|Ragnar"
  "dump1090|dump1090 (ADS-B)"
)

# Heavy/optional apt packages pulled OUT of the .deb Depends so the store's
# package-transaction stays short enough to finish under its install timeout
# (M5APPSTORE_PACKAGE_TIMEOUT). Installed here, after the package install, with
# --no-install-recommends to avoid the giant SoapySDR/matplotlib/wireshark
# Recommends chains that made a fresh store install time out and roll back.
# python3-scapy is here (not a hard Depend) on purpose: it Recommends ipython3,
# which pulls the whole ipython + matplotlib/scipy/sympy stack, blowing the
# store transaction past its timeout. Installed with --no-install-recommends it
# is a lean library install, which is all RaspyJack's payloads need.
APTEXTRAS_PKGS="python3-scapy firmware-realtek firmware-atheros firmware-misc-nonfree \
rtl-sdr rtl-433 gpsd python3-gps mpv ffmpeg yt-dlp bluez-alsa-utils \
chocolate-doom freedoom john john-data reaver autossh ettercap-text-only \
dsniff tshark php-cli xvfb xdotool libglib2.0-dev wifite mdk3 mdk4 \
 gobuster smbclient ldap-utils multimon-ng direwolf python3-impacket"

# Keep the device usable during source builds: low CPU/IO priority and pin to
# 2 cores (taskset also caps nproc, so `make -j$(nproc)` builds stay at 2 jobs).
LOWPRIO=""
command -v nice    >/dev/null 2>&1 && LOWPRIO="nice -n 19"
command -v ionice  >/dev/null 2>&1 && LOWPRIO="$LOWPRIO ionice -c3"
command -v taskset >/dev/null 2>&1 && [ "$(nproc 2>/dev/null || echo 1)" -gt 2 ] && LOWPRIO="$LOWPRIO taskset -c 0,1"

py() { python3 - "$@"; }

# Hard wall-clock cap on any single command, so a stalled download/build/apt-lock
# can never hang provisioning forever (the "waited all night, never 100%" bug):
# provision.sh must always reach finalize() so the first-boot gate releases.
# TERM first, SIGKILL 20s later if it ignores it.
run_to() { local t="$1"; shift; timeout --signal=TERM --kill-after=20 "$t" "$@"; }
# run_to is a shell function: it must come BEFORE $LOWPRIO. nice/ionice exec a
# real binary, so "$LOWPRIO run_to ..." fails with 127 without running anything.

# A timeout can kill apt in the middle of dpkg; finish the interrupted
# configuration so the next apt call is not refused.
apt_repair() { DEBIAN_FRONTEND=noninteractive run_to 300 dpkg --configure -a; }

# Failures while offline say nothing about the tool and must not count as attempts.
online() { run_to 20 wget -q --spider --timeout=8 --tries=2 https://deb.debian.org/; }

# A tool that keeps failing must not retry on every boot forever. After
# MAX_ATTEMPTS passes it is marked "skipped" (terminal) so provisioning can
# complete instead of blocking the gate indefinitely.
MAX_ATTEMPTS="${RJ_PROVISION_MAX_ATTEMPTS:-3}"
# Soft cap for a whole provisioning pass; past it we stop starting new tools and
# finalize, leaving the rest for the next boot.
RUN_DEADLINE="${RJ_PROVISION_RUN_DEADLINE:-2400}"
_attempts_file() { echo "/var/lib/raspyjack/$1.attempts"; }
_gaveup_file()   { echo "/var/lib/raspyjack/$1.gaveup"; }
_attempts_get()  { cat "$(_attempts_file "$1")" 2>/dev/null || echo 0; }
_attempts_bump() { local n; n=$(( $(_attempts_get "$1") + 1 )); echo "$n" > "$(_attempts_file "$1")"; echo "$n"; }

status_init() {
  py "$STATUS" "${TOOLS[@]}" <<'PY'
import json,sys,time
path=sys.argv[1]; tools=sys.argv[2:]
try: d=json.load(open(path))
except Exception: d={}
steps={s["name"]:s for s in d.get("steps",[])}
out=[]
for t in tools:
    name,label=t.split("|",1)
    prev=steps.get(name,{})
    out.append({"name":name,"label":label,
                "state":prev.get("state","pending"),
                "detail":prev.get("detail","")})
d={"overall":"running","started":d.get("started") or time.strftime("%Y-%m-%dT%H:%M:%S"),
   "updated":time.strftime("%Y-%m-%dT%H:%M:%S"),"steps":out}
json.dump(d,open(path,"w"),indent=2)
PY
}

set_step() { # name state detail
  py "$STATUS" "$1" "$2" "${3:-}" <<'PY'
import json,sys,time
path,name,state=sys.argv[1:4]
detail=sys.argv[4] if len(sys.argv)>4 else ""
try: d=json.load(open(path))
except Exception: d={"steps":[]}
for s in d.setdefault("steps",[]):
    if s["name"]==name: s["state"]=state; s["detail"]=detail; break
else:
    d["steps"].append({"name":name,"label":name,"state":state,"detail":detail})
d["updated"]=time.strftime("%Y-%m-%dT%H:%M:%S")
json.dump(d,open(path,"w"),indent=2)
PY
  echo "[$(date +%H:%M:%S)] $1 -> $2 ${3:-}"
}

finalize() { # done | partial
  py "$STATUS" "$1" <<'PY'
import json,sys,time
path,overall=sys.argv[1:3]
try: d=json.load(open(path))
except Exception: d={}
d["overall"]=overall; d["updated"]=time.strftime("%Y-%m-%dT%H:%M:%S")
json.dump(d,open(path,"w"),indent=2)
PY
}

# ---------------------------------------------------------------- tools

# Some images only enable Debian 'main' (no non-free-firmware), so a package can
# be unknown to apt. That is permanent, not a failure worth retrying every boot.
has_install_candidate() {
  local candidate
  candidate=$(LC_ALL=C apt-cache policy "$1" 2>/dev/null | awk '/Candidate:/ {print $2}')
  [ -n "$candidate" ] && [ "$candidate" != "(none)" ]
}

do_aptextras() {
  local marker=/var/lib/raspyjack/aptextras.done
  [ -f "$marker" ] && { set_step aptextras done "already installed"; return 0; }
  set_step aptextras installing "apt install (no-recommends)"
  # DPKG::Lock::Timeout: the package postinst triggers this service while the
  # store's own apt transaction may still hold the dpkg lock, so wait for it
  # instead of failing the task.
  local APT="apt-get -o DPKG::Lock::Timeout=600 install -y --no-install-recommends"
  local available="" skipped="" p
  for p in $APTEXTRAS_PKGS; do
    if has_install_candidate "$p"; then available="$available $p"; else skipped="$skipped $p"; fi
  done
  # With no candidate at all the apt lists are probably empty (failed update):
  # fail so it is retried, instead of marking the step done with nothing installed.
  if [ -z "$available" ]; then
    set_step aptextras failed "no installable packages, apt lists empty? (will retry)"; return 1
  fi
  local done_detail=""
  if [ -n "$skipped" ]; then
    echo "aptextras: skipping packages with no candidate in the enabled apt sources:$skipped"
    done_detail="skipped:$skipped"
  fi
  if DEBIAN_FRONTEND=noninteractive run_to 1800 $LOWPRIO $APT $available; then
    touch "$marker"; set_step aptextras done "$done_detail"; return 0
  fi
  apt_repair
  # Retry once package-by-package so one failing package can't fail them all.
  local ok=1
  for p in $available; do
    if [ "$SECONDS" -ge "$RUN_DEADLINE" ]; then ok=0; break; fi
    DEBIAN_FRONTEND=noninteractive run_to 600 $LOWPRIO $APT "$p" || { ok=0; apt_repair; }
  done
  if [ "$ok" -eq 1 ]; then touch "$marker"; set_step aptextras done "$done_detail"; return 0; fi
  set_step aptextras failed "some packages failed (will retry)"; return 1
}

do_kismet() {
  command -v kismet >/dev/null 2>&1 && { set_step kismet done "already installed"; return 0; }
  set_step kismet installing "adding repo"
  local cn
  cn=$(. /etc/os-release 2>/dev/null; echo "${VERSION_CODENAME:-trixie}")
  case "$cn" in bookworm|trixie) ;; *) cn=trixie ;; esac
  run_to 60 wget -qO - https://www.kismetwireless.net/repos/kismet-release.gpg.key 2>/dev/null \
    | gpg --dearmor > /usr/share/keyrings/kismet-archive-keyring.gpg 2>/dev/null
  echo "deb [signed-by=/usr/share/keyrings/kismet-archive-keyring.gpg] https://www.kismetwireless.net/repos/apt/release/$cn $cn main" \
    > /etc/apt/sources.list.d/kismet.list
  run_to 180 apt-get update -qq 2>/dev/null
  set_step kismet installing "apt install"
  if run_to 900 apt-get install -y --no-install-recommends kismet 2>/dev/null; then
    systemctl disable kismet 2>/dev/null; systemctl stop kismet 2>/dev/null
    if [ ! -f /etc/kismet/kismet_raspyjack.conf ]; then
      mkdir -p /etc/kismet
      printf 'httpd_bind_address=127.0.0.1\nhttpd_port=2501\nlog_prefix=%s/loot/kismet/logs\n' "$LEGACY_DIR" \
        > /etc/kismet/kismet_raspyjack.conf
    fi
    command -v kismet >/dev/null 2>&1 && { set_step kismet done ""; return 0; }
  fi
  set_step kismet failed "apt install failed (will retry)"; return 1
}

do_dump1090() {
  command -v dump1090 >/dev/null 2>&1 && { set_step dump1090 done "already installed"; return 0; }
  set_step dump1090 installing "build deps"
  run_to 600 apt-get install -y --no-install-recommends librtlsdr-dev libncurses-dev pkg-config build-essential 2>/dev/null
  set_step dump1090 installing "compiling"
  local b="$TMPDIR/dump1090-build"
  rm -rf "$b"; run_to 180 git clone --depth 1 https://github.com/flightaware/dump1090 "$b" 2>/dev/null
  if ( cd "$b" && run_to 900 $LOWPRIO make BLADERF=no HACKRF=no LIMESDR=no -j"$(nproc)" 2>/dev/null && cp dump1090 /usr/local/bin/ ); then
    rm -rf "$b"; set_step dump1090 done ""; return 0
  fi
  rm -rf "$b"; set_step dump1090 failed "build failed (will retry)"; return 1
}

do_pyboy() {
  python3 -c 'import pyboy' >/dev/null 2>&1 && { set_step pyboy done "already installed"; return 0; }
  set_step pyboy installing "sdl2 + pip"
  if run_to 900 $LOWPRIO bash "$APP_DIR/scripts/install_pyboy.sh" 2>/dev/null && python3 -c 'import pyboy' >/dev/null 2>&1; then
    set_step pyboy done ""; return 0
  fi
  set_step pyboy failed "install failed (will retry)"; return 1
}

do_ragnar() {
  # Use a marker, NOT `import headlessRagnar` as the idempotency check: that
  # import pulls Flask/pandas/scapy and is very slow/CPU-heavy on this device,
  # so it must not run on every provisioning pass.
  local marker=/var/lib/raspyjack/ragnar.done
  [ -f "$marker" ] && { set_step ragnar done "already installed"; return 0; }
  set_step ragnar installing "apt + pip deps"
  if run_to 1200 $LOWPRIO bash "$APP_DIR/scripts/install_ragnar_port.sh" 2>/dev/null \
     && python3 -c 'import flask_socketio, sqlalchemy, paramiko' >/dev/null 2>&1; then
    touch "$marker"; set_step ragnar done ""; return 0
  fi
  set_step ragnar failed "deps failed (will retry)"; return 1
}

do_proxmark3() {
  command -v pm3 >/dev/null 2>&1 && { set_step proxmark3 done "already installed"; return 0; }
  # This device has very little RAM (~352 MB); a parallel proxmark3 build OOMs
  # and crashes it. Build SINGLE-THREADED (taskset -c 0 => nproc=1 => make -j1)
  # with a temporary 2 GB swapfile, low priority. Slow but does not crash.
  set_step proxmark3 installing "compiling single-thread (long, ~30-60 min)"
  local SW=/var/swap.rjprov rc=1
  if [ ! -f "$SW" ]; then
    ( fallocate -l 2G "$SW" 2>/dev/null || dd if=/dev/zero of="$SW" bs=1M count=2048 2>/dev/null ) \
      && chmod 600 "$SW" && mkswap "$SW" >/dev/null 2>&1 && swapon "$SW" 2>/dev/null
  fi
  nice -n 19 ionice -c3 taskset -c 0 bash "$APP_DIR/scripts/install_proxmark3.sh" 2>/dev/null
  command -v pm3 >/dev/null 2>&1 && rc=0
  swapoff "$SW" 2>/dev/null || true; rm -f "$SW" 2>/dev/null || true
  if [ "$rc" -eq 0 ]; then set_step proxmark3 done ""; return 0; fi
  set_step proxmark3 failed "build failed (will retry)"; return 1
}

# ---------------------------------------------------------------- run

status_init
run_to 180 apt-get update -qq 2>/dev/null || true

START=$SECONDS
blocking=0   # 1 => at least one tool still wants a retry on the next boot
for entry in "${TOOLS[@]}"; do
  name="${entry%%|*}"
  # Gave up on an earlier boot: keep it terminal, never re-run.
  if [ -f "$(_gaveup_file "$name")" ]; then
    set_step "$name" skipped "skipped (gave up after $MAX_ATTEMPTS tries)"
    continue
  fi
  # Soft per-pass deadline: stop starting new tools, finish them next boot,
  # so one slow tool can't make a single pass run unbounded.
  if [ $(( SECONDS - START )) -ge "$RUN_DEADLINE" ]; then
    echo "run deadline reached; deferring $name to next boot"
    blocking=1
    continue
  fi
  if "do_${name}"; then
    rm -f "$(_attempts_file "$name")" 2>/dev/null || true
  elif ! online; then
    echo "$name failed while offline; not counted as an attempt"
    blocking=1
  else
    apt_repair
    n=$(_attempts_bump "$name")
    if [ "$n" -ge "$MAX_ATTEMPTS" ]; then
      : > "$(_gaveup_file "$name")"
      set_step "$name" skipped "skipped (gave up after $MAX_ATTEMPTS tries)"
    else
      blocking=1   # transient failure, retry next boot
    fi
  fi
done

# Provisioning is "complete" once every tool is either installed or permanently
# skipped. Only a tool that still wants a retry keeps it partial. This guarantees
# DONE_MARKER is set within MAX_ATTEMPTS boots, so the first-boot gate always
# releases instead of waiting forever on an endless retry.
if [ "$blocking" -eq 0 ]; then
  finalize done
  touch "$DONE_MARKER"
  systemctl disable raspyjack-provision.service 2>/dev/null || true
  echo "==== provisioning complete ===="
else
  finalize partial
  echo "==== provisioning partial — will retry on next boot ===="
fi
exit 0
