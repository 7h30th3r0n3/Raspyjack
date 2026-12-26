# Optional learned-channel monitor dwell

With USB Monitor enabled and its adapter scope set to All USB, the existing
Popular + full sweeps choice can lengthen listening on learned channels inside
the monitor's full-channel plan. Full + popular (2 USB) applies the same optional
weighting to one stable listener when at least two listeners are available.
Auto, Monitor Off, the diagnostic monitor mode and the older single-listener
Balanced/Flock plans keep their existing behavior.

The baseline remains 150 ms per channel. Only frequencies positively represented
in the existing bounded, completed-recording history may receive up to 250 ms.
Each radio receives at most 600 ms of extra requested dwell per plan, and only
while the requested cycle, including the existing 30 ms switch estimate per
step, fits within 12 seconds. This is a planning limit, not a driver deadline:
the helper's slower `iw` fallback uses at least 250 ms per visit, and actual
switches, errors and scheduling delays can take longer. A measured cycle above
the planning limit disables extra dwell on the next plan.

Weighting happens after the existing full-channel allocation. It cannot remove
a channel, add one outside the radio's enabled capability, add duplicate visits,
or bypass the 64-step limit. The existing oldest-unvisited-first overflow policy
continues to schedule channels omitted from a full plan. The available extra
budget rotates among learned frequencies rather than always rewarding the
lowest channel numbers. The history reader runs in a bounded background worker,
excludes the current Wardrive recording, and is cancelled when the session stops.
Missing, expired or failed history restores baseline dwell.

This is an independent monitor schedule. Monitor and Direct modes retain their
existing ownership boundary from managed shared scans; this feature does not
claim exclusive channels across monitors, NetworkManager and nodes. The monitor
toggle stays independently selectable. The mode's diagnostic state must label
this as independent monitor dwell, never as Channels shared.

The helper already accepts explicit per-step monitor dwell, constrained to
60–1000 ms on legal frequencies and 20 MHz width. Managed USB scans accept a
frequency list but expose no per-channel dwell field in the current helper API.
Native Scout/node PLAN messages provide uniform active minimum/maximum and
passive times, not learned per-channel times. Their firmware and timings remain
unchanged.

Longer popular-channel visits may improve the chance of hearing intermittent
frames there, but can delay detections on other channels while moving. This
prototype does not establish higher network yield, faster scans, better alerts,
or a fix for large-recording slowdowns. Software validation covers bounded plans,
coverage fairness, mode gates, history expiry and lifecycle cleanup. Radio,
alert-onset and long-drive acceptance require separate hardware comparison.
