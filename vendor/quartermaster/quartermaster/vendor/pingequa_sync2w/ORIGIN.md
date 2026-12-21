# SYNC-2W host engine

Source: https://github.com/pingequalab/esp32-c5-companion

Pinned revision: d96377492e171a6fe3fee1a28938aaee60d89b8f (v0.4.0-rc3)

File: `host/rpi_sync2w/scout_sync2w.py`.

The only code change is removal of its unused `import glob` so the host
project's full lint check remains enabled. No transport behavior was changed.

Original source SHA-256 (CRLF checkout):
`1fded5c663101de8e0ddfac974bc41913de81d6aeda347a586a992d2702cfc6a`

Local source SHA-256 (CRLF checkout):
`e2e3d2dbde7ec362f3f39bbfaf710ef2216746af0bdca515b7a6322b83662c9e`

Canonical LF source hashes, checked by the portable test suite:

* Upstream: `1eb60a4444beb3758fd0305c30f04463ab323bb5a20e5ae0a5e36aafdeda2f39`
* Local: `9cd48f961d1979a2a195acbc4b08ce5985a2538522e90c4b02d5e1af0415355c`

Copyright 2026 PINGEQUA Lab. MIT license is included in LICENSE.

Quartermaster uses only its GPIO transport and engine classes in a private
per-connection worker. It does not invoke the upstream PTY daemon, unload a
driver, change the USB mux, or automatically reconnect an interrupted session.
The surrounding Quartermaster adapter is maintained separately under the
project license. Upstream throughput targets are not hardware acceptance
results for this integration.
