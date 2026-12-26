# SYNC-2W host engine

Source: https://github.com/pingequalab/esp32-c5-companion

Pinned revision: b529da7fcae00802cc6e989720292a28fb4833b4 (v0.4.1)

Files:
* `host/rpi_sync2w/scout_sync2w.py`
* `host/rpi_sync2w/sync2w_fast.c`

Both upstream files are vendored unmodified with LF line endings.

Canonical LF source SHA-256 hashes, checked by the portable test suite:

* `scout_sync2w.py`: `30d012647a1660005332237f8a1ec896d21b844b59a3b1540baa09e022e3ef8d`
* `sync2w_fast.c`: `6fe0295aef6edefb5cf5a63be930753d13a693405d16e52d4daf154203af125a`

`qm_sync2w_worker.c` is Quartermaster's constrained single-file C worker
wrapper around `sync2w_fast.c` (`-DSYNC2W_SHARED_LIB`). It omits the upstream
public PTY daemon, driver-unloading flags, mux-writing flags and automatic
session reconnect loop, exposing only the private per-connection `--worker`
JSON pipe protocol and `--self-test`.

Copyright 2026 PINGEQUA Lab. MIT license is included in LICENSE.

Quartermaster uses only the SYNC-2W v4 GPIO transport and engine in a private
per-connection worker. It does not invoke the upstream PTY daemon, unload a
driver, change the USB mux, drive BCM23, or automatically reconnect an
interrupted session. The surrounding Quartermaster adapter is maintained
separately under the project license.
