# Scout GPIO FLOW2 transport reference

This reference describes Quartermaster's experimental Scout-specific transport, for developers adapting a
host or firmware. It does not describe PINGEQUA's factory serial protocol or change another project's radio
protocol. Read the [hardware and attribution guide](Scout-Cap.md) and [FLOW acceptance status](Scout-GPIO-Flow.md)
before using a build. No published factory firmware is modified by these instructions.

## Source map and profile boundaries

| Responsibility | Source |
| --- | --- |
| Wire encoding, bounded queue, compact native records | [scout_flow](../firmware/quartermaster-node/main/scout_flow/) |
| C API for the transport core | [scout_poll_v2.h](../firmware/quartermaster-node/main/scout_flow/scout_poll_v2.h) |
| C5 UART ownership and idle TX state | [scout_gpio_uart.c](../firmware/quartermaster-node/main/scout_gpio_uart.c) |
| Relay backlog, atomic admission and preserved age | [scout_backlog.c](../firmware/quartermaster-node/main/scout_backlog.c) and [uplink.c](../firmware/quartermaster-node/main/uplink.c) |
| Physical host profile and serial lease | [scout_managed.py](../quartermaster/nodes/scout_managed.py) and [scout_gpio.py](../quartermaster/nodes/scout_gpio.py) |
| Explicit persistent setup and marker validation | [scout_gpio_setup.py](../tools/scout_gpio_setup.py) and [scout_profile.py](../quartermaster/nodes/scout_profile.py) |
| Injected host frame exchange and logical client | [scout_poll.py](../quartermaster/nodes/scout_poll.py) |
| Whole-record adapter and observation-age bounds | [scout_port.py](../quartermaster/nodes/scout_port.py) |
| Explicit connection and cached status UI | [scout_link.py](../quartermaster/ui/scout_link.py) |
| Separate build and compiled-profile checks | [build-scout-gpio-flow.sh](../firmware/quartermaster-node/build-scout-gpio-flow.sh) and [check_scout_gpio_build.py](../tools/check_scout_gpio_build.py) |

The FLOW build enables `CONFIG_QM_SCOUT_GPIO_FLOW`; the identity bench uses the older, separate core.
Normal USB/generic images do not select FLOW. The host requires an explicitly accepted `FirmwareProfile`,
CardputerZero platform, reviewed kernel and exact native identity/capabilities. A saved node name or C5 chip
type is not a board identity. Do not widen the allowlist to make an unverified firmware image connect.

## Electrical and serial ownership

The reviewed path is host BCM7 TX to C5 GPIO6 RX, and C5 GPIO7 TX to host BCM22 RX. GPS remains on the
independent host BCM14/15 UART. The host display keeps SPI CS0 while the unused CS1 connection is reserved
for Scout. The host validates that mapping, display binding, GPS clock and exclusive serial ownership.
The existing Raspberry Pi firmware UART driver is used; no replacement kernel driver is required.

Exp.3 uses **38400 baud, eight data bits, no parity, one stop bit, no hardware flow control**. Host terminal
settings are raw: no newline conversion, echo, canonical mode or software flow control. USB and top-connector
power must not be connected simultaneously. The host's shared rail manager retains an already-on top supply
while the managed connection owns it; the transport does not seize power from GPS or another owner.

The firmware leaves C5 TX high impedance at boot. It attaches TX only to answer a validated host request,
keeps it attached during the lease, and releases it on close, expiry, failure or USB takeover. Detaching after
every reply is deliberately avoided because physical TX release can introduce a trailing byte. That byte is
not permitted inside an active framed exchange. A failed device write/drain disables this UART adapter until
restart; it does not trigger an automatic reset.

The host uses four-byte request bursts with a one-millisecond gap, one outstanding request, fixed raw reads,
and a maximum 500 ms deadline through reception of the complete reply. Only after that check passes, the
nonblocking surplus-byte check and full frame validation have a separate 100 ms host completion budget.
This allowance adds no blocking read, retry or serial write. The recorded receive timestamp is the same
monotonic sample that passed the complete-read deadline; subsequent validation and delivery delay remains
in the observation-age calculation. Partial or late replies, extra bytes, invalid frames and exceeded
completion budgets still terminate the transport. A guard runs between transactions, never while waiting
for the reply. These are host implementation choices, not general UART timing guarantees.

## Wire format

All multibyte integers are little-endian. CRC is CRC-16/CCITT with polynomial `0x1021`, initial value
`0xffff`, no reflected bits and no final XOR. It covers every decoded frame byte except the final two CRC
bytes. CRC detects accidental corruption; it provides no authentication or confidentiality.

| Decoded offset | Width | Field |
| --- | --- | --- |
| 0 | 1 | High nibble `2`; low nibble message kind |
| 1 | 4 | Nonzero session identifier |
| 5 | 2 | Logical record or command sequence |
| 7 | 1 | Zero-based fragment index |
| 8 | 6 for requests, 21 for replies | Payload, zero-padded |
| 14 for requests, 29 for replies | 2 | CRC |

A request is 16 decoded bytes encoded as `~`, 22 URL-safe Base64 characters without `=`, and LF: exactly
**24 wire bytes**. A reply is exactly **31 binary bytes**, including its CRC; it has no line terminator.
Noncanonical Base64, nonzero padding, mismatched sequence/session and surplus response bytes are errors.
Do not use a line-oriented reader for replies.

| Kind | Value | Direction and purpose |
| --- | --- | --- |
| OPEN / OPENED | 1 / 2 | Open one session / report transport limits and uptime |
| POLL / DATA | 3 / 4 | Request a record fragment / return that fragment |
| ACK | 5 | Acknowledge a complete record and request the next record atomically |
| EMPTY | 7 | No current record; carries uptime and queue/exhaustion state |
| STATUS / STATS | 8 / 9 | Obtain bounded device counters |
| CLOSE | 10 | End a session silently; no reply |
| CLOCK / TIME | 11 / 12 | Obtain a bounded uptime sample |
| COMMAND | 13 | Submit one six-byte fragment of a native command envelope |
| COMMAND_ACK / COMMAND_ACCEPTED | 14 / 15 | Acknowledge an intermediate fragment / accept the complete command |

Kind 6 is reserved. OPEN, STATUS, CLOCK and CLOSE use zero sequence, fragment and payload. Unknown or
invalid requests do not cause arbitrary text output. OPEN cannot replace another active session.

The OPENED payload contains opened uptime at offset 0 (`u32`), maximum native line length at 4 (`u16`, 240),
protocol value 2 at 6, queue size 16 at 7, and control reservation 4 at 8. At 9 it carries the MCU boot reset
reason; offset 10 is reset-metadata format 1. Offsets 11–20 are zero. Earlier experimental firmware used zero
for both metadata fields; that means no reset metadata, not proof of a power-on reset. Firmware identity is
verified separately through the native HELLO/identity exchange.

STATS and TIME carry uptime (`u32`), queued count (`u8`), exhaustion flags (`u8`), then three `u32` counters:
capacity refusals, abandoned records and invalid frames. Remaining bytes are zero. EMPTY carries the first
six bytes only, followed by zeros. Flag bit 0 means record sequence exhaustion; bit 1 means command sequence
exhaustion. Sequences do not wrap within a session.

## Records, acknowledgement and commands

The DATA fragments concatenate to this record envelope:

| Offset | Width | Meaning |
| --- | --- | --- |
| 0 | 2 | Encoded-record byte length, 1–241 |
| 2 | 4 | Serialization uptime in milliseconds |
| 6 | 4 | First-served uptime, frozen on the first fragment |
| 10 | 4 | Native observation uncertainty radius in milliseconds; `0xffffffff` means unknown |
| 14 | Encoded length | Losslessly encoded native record |

Poll sequence 0, fragment 0 requests the next record. Later fragments specify its assigned sequence.
Each DATA contributes 21 envelope bytes. Only the final fragment may contain padding, which must be zero.
ACK names the completed sequence and last fragment, and contains the CRC of the complete unpadded envelope
in payload bytes 0–1; bytes 2–5 are zero. The engine requires every fragment to have been served before it
accepts that ACK. Its reply is the next record's first DATA or EMPTY, avoiding a separate empty acknowledgement.
The host must retain that reply's original request/receive timestamps if it prefetches the next record.

The compact codec reconstructs the exact native line, including identity, SSID bytes, numeric spelling and
checksum. Unsupported or noncanonical forms use an opaque encoding. It does not silently shorten names,
change RSSI/cipher values or replace the source. Use the reference codec and fixtures rather than inventing
a second compact layout from the field table.

A command envelope is native-line length (`u16`), CRC of that line (`u16`), two zero bytes, and the native
line. COMMAND fragments carry six bytes each with zero tail padding. The engine exposes a completed command
once, after full CRC verification. COMMAND_ACCEPTED means transport acceptance; the native application's
acknowledgement is a separate record. Command and observation sequences are independent.

Duplicate valid polls replay the same fragment. An exact duplicate of the most recent ACK replays its cached
response without removing another record. These core properties make duplicates testable; the production
host still **does not retry an ambiguous physical exchange**. Partial writes, malformed replies, timeouts or
surplus bytes make the exchange terminal. At a fully consumed frame boundary, cancellation can send silent
CLOSE; after ambiguous I/O, no further write is attempted.

## Queue and lifetime rules

One external mutex serializes every C API call. The portable engine performs no I/O, allocation or timer
creation. `qm_sp2_tick()` expires an idle lease after 30 seconds. The adapter must call it even when no bytes
arrive. `qm_sp2_generation()` fences producer queues across reconnects; enqueue uses the expected generation
and original serialization time. Old-session records cannot enter a new connection.

There are 16 core slots: at most 12 data records and 15 control records, constrained by total free capacity.
This reserves four slots against data saturation and at least one against control saturation. Selection
serves at most four controls before waiting data, without interrupting a partially served record. Sequence
numbers are assigned at selection, not enqueue, so priority does not reorder transport sequence numbers.
Upstream queues also preserve records and use bounded fairness. A relay frame is accepted only after the
corresponding backlog capacity has been reserved; refusal must not be reported as successful forwarding.

A full queue is backpressure, not proof of lost data. Producers must retain/retry or count an actual discard.
Lease teardown can abandon queued records and exposes that count. Session, sequence and queue exhaustion
must be visible; do not silently wrap, reset counters or claim arbitrary cluster capacity.

At a nominal 50 ms physical reply interval, 21 payload bytes per reply gives a theoretical upper bound of
420 payload bytes per second, before envelopes, commands and status traffic. This is not measured useful
record throughput. The actual idle test's median transaction was about 59 ms; its aggregate count also
includes deliberate idle gaps. Neither figure establishes a sustainable scanner or cluster rate.

## Observation time and GPS

Serialization time is not capture time. The native record's age is relative to serialization. The host combines
it with the device's serialization/first-served interval, the actual first request/reply bounds, all later
fragment/ACK delay, and an explicitly supplied clock-rate bound. No default clock-accuracy measurement is
claimed. A placement policy must also accept historical GPS use.

The native uncertainty field is a **symmetric radius**, not a full width. Local Wi-Fi uses measured scan start
and end around its midpoint; SDK timeout ambiguity stays latched until node restart. BLE and legacy wireless
relays use unknown uncertainty because their upstream reception/capture interval is not bounded. Unknown
time is retained as unknown. Host policy limits observation age to 15 seconds and total interval width to
one second, and requires covering GPS history. Loosening those limits is a behavior change, not a transport fix.

Do not overwrite legacy relay timing with the hub's receipt time, or place delayed records at the current GPS
position. The GPIO source marker and timing metadata remain additive; ordinary USB-node behavior is separate.

## Reproduce the software checks

Set up the Python environment from [CONTRIBUTING](../CONTRIBUTING.md). The native tests also need a C/C++
compiler on Linux. These tests inject I/O and clocks; they do not open a physical serial port or radio.

```sh
python -m pytest -q tests/test_scout_flow_core.py tests/test_scout_poll_host.py \
  tests/test_scout_gpio_uart.py tests/test_scout_idle_serial.py \
  tests/test_scout_managed.py tests/test_scout_managed_lifecycle.py \
  tests/test_scout_managed_positions.py tests/test_scout_power.py \
  tests/test_scout_backlog.py tests/test_scout_flow_stack.py
```

The native fixtures cover framing, corruption, incomplete/duplicate transactions, queue fairness, epochs,
reset metadata and exact codec round trips. Host tests cover real pseudo-terminal byte handling, timeout and
cancellation boundaries, identity mismatch, late callbacks and position uncertainty. Build the profile with
the [separate FLOW build command](Scout-GPIO-Flow.md#developer-implementation-and-builds); preserve exact
compiler/SDK, source revision and image digest when assessing a hardware result.

For another firmware project, keep its public protocol distinct or explicitly negotiate compatibility.
Reusing the portable core requires the repository's applicable license notices; attribution to PINGEQUA
does not imply that PINGEQUA endorses this CardputerZero adaptation. A passing native test suite is not a
substitute for cold-boot, power, display, GPS and sustained physical-link checks.
