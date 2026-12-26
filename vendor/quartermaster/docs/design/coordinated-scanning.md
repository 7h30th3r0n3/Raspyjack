# Coordinated channel visits

All three Channel priority modes use the shared allocation runtime. The common layer assigns legal,
user-enabled channel shares; visit mode controls requests within those shares. It does not grant another
radio's channels or bypass ownership checks. This feature has not established a physical speed
or network-yield improvement.

## Configuration and migration

`system.scan_policy.visit_mode` accepts `auto`, `popular` and `coordinated`. The former `shared` value and
invalid values normalize to `auto`. Config loading performs this normalization before validating choices,
without writing the file or altering other settings. Existing explicit radio bands retain their separate
schema and validation. Activity settings remain locked through GPS wait, recording, Stop and saving.

| Value | Visit behavior within the assigned shares |
| --- | --- |
| `auto` | Full assigned sweeps for each participant. |
| `popular` | Popular revisits on eligible USB shares, interleaved with full assigned sweeps. |
| `coordinated` | One stable eligible USB uses popular revisits when at least two eligible USB radios participate; all others use full assigned sweeps. |

Native nodes continue their full assigned plans. Supported native wireless leaves participate only with
fresh `coord1` receipts through a hub that also advertises that capability. Older and third-party wireless
nodes retain independent operation and are reported separately. Monitor and Direct scans retain their
separate owners; exact coordination does not silently disable them. Radio tuning uses the same exclusive
owner as shared USB scanning and records its restoration state in that lease.

## Common safety boundaries

The [shared-channel runtime](shared-channels.md) remains responsible for capability limits, saved bands,
fresh internal/native evidence, staged expansion before reduction, identity and generation fencing,
hotplug recovery and bounded retry. Popularity cannot change any of those permissions. Every priority
request must be a subset of its pinned current share, and every full request must match that share.
Changes to a share invalidate visit evidence from the previous generation.

For a USB participant using popular visits, the first priority request uses the ordinary learned
subset across its assigned bands. The second existing priority slot narrows to positively learned
5 GHz frequencies in that subset when possible. No additional slot is created: the two-successful-pass
limit and 15-second due-full threshold remain in force. Failed or stale completions cannot consume a
slot, and an expired history profile or changed share requires full coverage as before. This is a
request-frequency policy, not a driver dwell control or proof of faster physical scanning.

Usable history is loaded outside scan callbacks. Missing or unusable history uses full assigned sweeps.
An empty share waits without issuing an unrestricted request or creating a fake completed scan. A full
sweep receipt describes completed assigned work; neither it nor a native PLAN/START/status or correlated
wireless lease receipt proves
that every network on those channels was heard.

The historical two-USB policy gave one radio unrestricted ordinary scans while another revisited a
subset. Current mixed mode preserves distinct visit roles within coordinated shares, removing that
deliberate full-band overlap. Transitional overlap during safe handoff remains permitted. The built-in
radio retains its ordinary NetworkManager and internet role; Bluetooth, GPS and other recording sources
keep their independent lifecycles.

## Status and compatibility

Current runtime reports use `policy=shared` and a bounded `visit_mode`, plus the existing allocation,
recovery and participant fields. `priority_usb_participant_count` and `full_usb_participant_count` describe
nonempty active USB cadence roles, bounded to 32 in total. Pending or recovering work is not presented as
a confirmed active role. Diagnostics omit raw identities, frequency lists and exception strings.

Historical saved reports without `visit_mode` retain their original interpretation. An older
`policy=coordinated` report can still show the full partner's age; it must not be interpreted as a current
exclusive allocation. **Independent scans restored** describes current confirmed fallback, while
**Channels shared** describes a settled shared plan.

Tests must cover legacy configuration aliases, unchanged unrelated settings, three-mode startup,
share-contained priority requests, periodic full requests, history absence, mixed-mode eligibility,
hotplug/Stop races, independent receivers and report compatibility. Physical acceptance still needs
matched Auto/popular/mixed recordings and recovery checks on the intended hardware.
