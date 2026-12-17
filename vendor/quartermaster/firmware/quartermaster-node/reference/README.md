# Scout GPIO build reference

This folder contains the diagnostic ELF for the reviewed Scout GPIO firmware
**1.3.2-scout-gpio-exp.3**. It is a build-check fixture, outside Quartermaster's runtime assets.
It is not a flash image and is not installed by the application package.

The compressed file expands to 9,764,192 bytes with SHA-256:

`2f2835150f6640323657f395acc14984ca03bdfb37f87697d10b5483083c4676`

The hardware-tested merged binary remains in `quartermaster/assets/node/scout/gpio/`
with SHA-256:

`709974203e296cf7df11ff3b878b60341d94879fa4ee31318f77a5c3f501b7a3`

The build uses ESP-IDF 5.5.5, CMake 4.0.3, the original empty compatibility component and the
pinned effective SDK configuration. Follow the [GPIO build instructions](../../../docs/Scout-GPIO-Flow.md#developer-implementation-and-builds).

The [comparison tool](../../../tools/check_scout_gpio_equivalence.py) pins the reference ELF,
the merged binary, canonical manifest and effective SDK settings. It validates both ESP images'
checksums and digests and binds each embedded ELF fingerprint to its actual ELF file. Entry point,
program-load ranges and bytes, BSS, section order, and all non-debug sections must match.
Only changes to the non-loaded `.debug_info`, `.debug_line`, `.debug_line_str` and `.debug_loc`
sections are permitted. Those sections must not overlap any program-load file range.

Windows and Linux toolchains can retain different non-loaded diagnostic metadata. When that changes
the embedded ELF fingerprint, only that fingerprint and its verified, derived integrity fields may
differ in the merged image. The fingerprint is runtime-visible diagnostic metadata. The result distinguishes
`exact_match` from `runtime_equivalent`; it never reports byte-for-byte identity for a differing image.
The hardware-tested firmware and its manifest are retained without modification. A rebuilt image is not
substituted for that firmware.

The ELF was screened for private paths and data before inclusion. Updating this reference requires
reviewing the new build inputs, image identity, hardware acceptance and public contents. Do not add
device flash dumps, credentials, local build receipts or private diagnostic logs to this directory.

