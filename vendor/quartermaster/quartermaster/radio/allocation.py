"""Automatic host-radio roles, separate from device ownership and scan execution.

A role is only a proposal. The caller must acquire an exclusive NetworkManager
lease before attaching the privileged scanner, and release that lease before
returning to ordinary scans. Physical capability reports are never rewritten.
"""

from quartermaster.system.radio_choices import frequency_band


def candidate(adapters, helper_adapters, *, enabled, previous=None, blocked=()):
    """Propose one tri-band USB for 5/6 GHz while built-in Wi-Fi covers 2.4 GHz.

    ``adapters`` contains only the enabled, selected scan radios. Fresh helper
    reports must agree with their physical identities and report a disconnected,
    unrouted device. The caller scopes ``enabled`` to the Cardputer profile with
    Monitor Off. Other USB radios retain ordinary full-band scans.

    Keep a previous stable identity when possible, regardless of interface or
    list order. ``blocked`` contains identities (or current interface names) that
    failed during this recording and must remain on ordinary scans.
    """
    if not enabled:
        return None
    internal = [a for a in adapters if a.get("external") is False and
                "2.4" in (a.get("bands") or ()) and a.get("type") != "803"]
    if not internal:
        return None
    live = {a.get("interface"): a for a in helper_adapters}
    previous = previous.get("radio_id") if isinstance(previous, dict) else previous
    blocked = set(blocked)
    choices = []
    for adapter in adapters:
        name, identity, phy = (adapter.get(k) for k in ("interface", "radio_id", "phy"))
        if (adapter.get("external") is not True or adapter.get("identity_ambiguous") or
                adapter.get("type") == "803" or not identity or not name or not phy or
                identity in blocked or name in blocked or
                not {"2.4", "5", "6"}.issubset(adapter.get("bands") or ())):
            continue
        # One physical radio cannot be both a keeper and the restricted scanner.
        if sum(a.get("phy") == phy for a in adapters) != 1 or \
                sum(a.get("radio_id") == identity for a in adapters) != 1:
            continue
        report = live.get(name, {})
        if (report.get("phy") != phy or not report.get("usb") or
                type(report.get("ifindex")) is not int or report["ifindex"] <= 0 or
                report.get("connected") is not False or report.get("default_route") is not False):
            continue
        # Intersect cached capabilities with the fresh helper report. A disabled
        # regulatory channel is never resurrected from an older hardware cache.
        allowed = {f for f in report.get("freqs") or () if type(f) is int}
        frequencies = sorted({f for f in adapter.get("freqs") or () if type(f) is int and
                              f in allowed and frequency_band(f) in ("5", "6")})
        if {frequency_band(f) for f in frequencies} != {"5", "6"}:
            continue
        # Pin the kernel interface incarnation from discovery through lease
        # acquisition. A reused wlan name is not permission to take its successor.
        choices.append({"interface": name, "radio_id": identity, "phy": phy,
                        "ifindex": report["ifindex"], "freqs": frequencies})
    return min(choices, key=lambda item: (item["radio_id"] != previous, item["radio_id"],
                                         item["interface"]), default=None)


def restricted(adapter, assignment, *, lease_ready=False, helper=None):
    """Attach a proposed role only after its exclusive lease is acknowledged."""
    if not lease_ready or helper is None or not isinstance(assignment, dict):
        return adapter
    if any(adapter.get(k) != assignment.get(k) for k in ("interface", "radio_id", "phy")):
        return adapter
    if type(assignment.get("ifindex")) is not int or assignment["ifindex"] <= 0:
        return adapter
    frequencies = assignment.get("freqs")
    if (not isinstance(frequencies, list) or not frequencies or
            any(type(f) is not int or frequency_band(f) not in ("5", "6") for f in frequencies) or
            {frequency_band(f) for f in frequencies} != {"5", "6"}):
        return adapter
    return dict(adapter, helper=helper, scan_policy="auto-highband", scan_bands=["5", "6"],
                scan_freqs=list(frequencies))
