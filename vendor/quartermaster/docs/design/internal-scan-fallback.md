# Independent internal Wi-Fi scans

With Monitor and Direct scans off, eligible USB radios and compatible native
nodes share their allowed frequencies. Internal Wi-Fi keeps ordinary application
scans throughout preparation, settled sharing, failures and recovery. Its scans
may overlap the controlled shares. The internal interface retains NetworkManager
ownership, its connection and its internet role.

Internal capabilities and ordinary scan completions never reserve frequencies,
remove 2.4 GHz work from USB/native radios, or qualify a controlled ownership
handoff. Two capable tri-band USB radios can receive disjoint shares of 2.4, 5
and 6 GHz while the internal radio also scans its supported channels. Physical
capabilities, regulatory restrictions and saved band choices constrain every
controlled share. Learned popular channels retain the existing preference for
capable USB radios over nodes.

The required controlled-channel target contains USB/native scopes, not the
independent internal scope. Stock hardware alone continues ordinary scanning
and reports Independent scanning. If a controlled participant disappears, its
previous target remains visible as unassigned controlled work until a capable
replacement qualifies; internal observations do not satisfy that claim.

Shared status reports `internal_scan_independent_count` and includes these
interfaces in `independent_participant_count`. `internal_background_uncontrolled`
remains true when internal interfaces are present. Diagnostics count internal
radios separately from shared radios. These values describe ownership and
application policy, not completed RF coverage or reception quality.

Settled USB/native shares remain disjoint among controlled participants.
Replacement handoffs can temporarily overlap as replacement coverage expands
before old work is reduced. Internal NetworkManager scans and other independent
receivers can overlap throughout the recording. The app does not claim globally
exclusive radio activity or disable autonomous scans.

A delayed duplicate native PLAN acknowledgement can arrive between STATUS
reports. Previously confirmed committed receipts retain only their original
deadline when the manager explicitly identifies this ordering gap. The pending
acknowledgement cannot extend that deadline. Stopped or refused nodes, errors,
changed requests, identities, owners, plans or scopes, and expired leases do not
qualify. Wireless coordination retains its existing receipt rules. This policy
changes neither native/Scout wire protocols nor firmware.

Monitor and Direct modes retain their existing independent paths and settings.
The NetworkManager wireless API documents `ssids` as the supported RequestScan
option: [NetworkManager Device.Wireless reference](https://networkmanager.dev/docs/api/latest/gdbus-org.freedesktop.NetworkManager.Device.Wireless.html).
