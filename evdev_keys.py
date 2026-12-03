"""
evdev_keys – TCA8418 keyboard reader for M5Stack CardputerZero
"""

import threading
import evdev
import os
import select
import time
from contextlib import closing
from pathlib import Path

def _keyboard_path():
    override = os.environ.get('RJ_KEYBOARD_DEVICE')
    if override:
        return override
    for name in Path('/sys/class/input').glob('event*/device/name'):
        try:
            if 'tca8418' in name.read_text().lower():
                return '/dev/input/' + name.parents[1].name
        except OSError:
            continue
    return '/dev/input/event3'

# Expose the selected path as before; update it if the event number changes.
EVDEV_DEVICE = _keyboard_path()

_KEYMAP = {
    103: 'KEY_UP_PIN',
    108: 'KEY_DOWN_PIN',
    105: 'KEY_LEFT_PIN',
    106: 'KEY_RIGHT_PIN',
    33:  'KEY_UP_PIN',
    44:  'KEY_LEFT_PIN',
    45:  'KEY_DOWN_PIN',
    46:  'KEY_RIGHT_PIN',
    28:  'KEY_PRESS_PIN',
    1:   'KEY3_PIN',
    57:  'KEY1_PIN',
    14:  'KEY2_PIN',
    15:  'KEY3_PIN',
}

_REVERSE_MAP = {}
for _code, _name in _KEYMAP.items():
    _REVERSE_MAP.setdefault(_name, []).append(_code)

_key_state = {}
_ignore_until_release = set()
_sync_lost = False
_lock = threading.Lock()
_device = None
_thread = None
_RAW_PIPE = "/dev/shm/rj_key_events"


_PAUSE_FLAG = "/dev/shm/rj_evdev_pause"


def _snapshot(device, suppress_held=False):
    """Called under _lock. EVIOCGKEY reports the current kernel state."""
    held = set(device.active_keys())
    _ignore_until_release.intersection_update(held)
    if suppress_held:
        _ignore_until_release.update(held)
    _key_state.clear()
    _key_state.update(dict.fromkeys(held - _ignore_until_release, True))


def reclaim_after_payload():
    """Discard payload-era events and keep its exit key out of the menu."""
    global _sync_lost
    with _lock:
        _key_state.clear()
        _ignore_until_release.clear()
        _sync_lost = False
        if _device is None:
            return
        try:
            # read_one is nonblocking. The reader uses this same lock to read
            # and publish each batch, so a buffered key cannot race the snapshot.
            while _device.read_one() is not None:
                pass
            _snapshot(_device, suppress_held=True)
        except OSError:
            # Disconnection is handled by the reader, which redetects the event node.
            pass


def _read_events(device):
    global _sync_lost
    for event in device.read():
        if event.type == evdev.ecodes.EV_SYN:
            if event.code == evdev.ecodes.SYN_DROPPED:
                _sync_lost = True
            elif _sync_lost and event.code == evdev.ecodes.SYN_REPORT:
                _snapshot(device)
                _sync_lost = False
        elif event.type == evdev.ecodes.EV_KEY and not _sync_lost:
            if event.value == 0:
                _ignore_until_release.discard(event.code)
                _key_state.pop(event.code, None)
            elif event.code not in _ignore_until_release:
                _key_state[event.code] = True


def _reader_loop():
    global _device, _sync_lost, EVDEV_DEVICE
    while True:
        if os.path.exists(_PAUSE_FLAG):
            time.sleep(0.2)
            continue
        try:
            path = _keyboard_path()
            with closing(evdev.InputDevice(path)) as device:
                try:
                    with _lock:
                        _snapshot(device, suppress_held=True)
                        _device, EVDEV_DEVICE = device, path
                    while not os.path.exists(_PAUSE_FLAG):
                        if select.select([device], [], [], 0.2)[0]:
                            with _lock:
                                try:
                                    _read_events(device)
                                except BlockingIOError:
                                    pass  # reclaim_after_payload drained this batch
                finally:
                    # Other threads must stop using the fd before closing it.
                    with _lock:
                        _device = None
                        _sync_lost = False
                        _key_state.clear()
                        _ignore_until_release.clear()
        except OSError:
            pass
        time.sleep(0.2)


def start():
    global _thread
    if _thread is not None:
        return
    _thread = threading.Thread(target=_reader_loop, daemon=True)
    _thread.start()


def is_pressed(button_name: str) -> bool:
    codes = _REVERSE_MAP.get(button_name, [])
    with _lock:
        return any(_key_state.get(c, False) for c in codes)


def is_key_pressed(evdev_code: int) -> bool:
    with _lock:
        return _key_state.get(evdev_code, False)


def any_pressed() -> bool:
    with _lock:
        return any(_key_state.values())


def get_pressed_button():
    with _lock:
        for code, pressed in _key_state.items():
            if pressed and code in _KEYMAP:
                return _KEYMAP[code]
    return None


def pause():
    try:
        with open(_PAUSE_FLAG, "w") as f:
            pass
    except Exception:
        pass
    import time
    time.sleep(0.3)


def resume():
    try:
        os.unlink(_PAUSE_FLAG)
    except OSError:
        pass


# Always start the reader thread. The loop itself honours _PAUSE_FLAG
# (it closes the device while the flag exists and reopens it once the flag is
# removed), so a stale flag left behind by a payload that was crashed or
# SIGKILL'd can no longer stop the keyboard from ever starting.
start()
