"""Exact channel limits of the approved Pingequa Companion firmware.

These are firmware capabilities, not a replacement country policy. Always
intersect them with the host country plan. The table is from radio_core.cpp at
b529da7fcae00802cc6e989720292a28fb4833b4; other C5 firmware keeps its own plan.
The accepted profile identifies the installed candidate, not remote attestation.
"""

from dataclasses import dataclass

from quartermaster.radio import planner


_SOURCE = "b529da7fcae00802cc6e989720292a28fb4833b4"
TRANSPORT = "scout-gpio-sync2w-v1"
_WORLD = 0x000001fe
_US = 0x03fffffe
_EU = 0x000ffffe
_CN = 0x03e001fe
_JP = 0x001ffffe
_RULES = {
    "01": (11, _WORLD), "AU": (13, _US), "BR": (13, _US),
    "CA": (11, _US), "CN": (13, _CN), "HK": (13, _US),
    "IN": (13, _CN), "JP": (14, _JP), "KR": (13, _US),
    "MX": (11, _US), "NZ": (13, _US), "TW": (11, _US), "US": (11, _US),
}
_RULES.update(dict.fromkeys(("AT", "BE", "BG", "CH", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR",
                             "GB", "GR", "HR", "HU", "IE", "IS", "IT", "LI", "LT", "LU", "LV", "MT",
                             "NL", "NO", "PL", "PT", "RO", "SE", "SI", "SK"), (13, _EU)))


@dataclass(frozen=True)
class _IdentityReceipt:
    link: object
    port: object
    factory: str
    legacy: str

    def matches(self, identity):
        return isinstance(identity, dict) and (identity.get("factory"), identity.get("legacy")) == (
            self.factory, self.legacy)


def bind_identity(link):
    """Keep the completed connector handshake proof on this connection only."""
    identity = link.identity
    link.companion_identity = _IdentityReceipt(link, link.port, identity["factory"], identity["legacy"])


def _identity_receipt(link):
    receipt = getattr(link, "companion_identity", None)
    if type(receipt) is _IdentityReceipt and receipt.link is link and receipt.port is link.port and \
            receipt.factory == link.node_id:
        return receipt
    return None


def accepts_identity(link, identity):
    """A new explicit identity must agree with the verified direct connection."""
    if link.AIR or link.transport != TRANSPORT:
        return True
    receipt = _identity_receipt(link)
    return receipt is not None and receipt.matches(identity)


def channels(country):
    """Host country channels the exact approved firmware can accept, never more."""
    top, mask = _RULES.get(country, _RULES["01"])
    high = {channel for index, channel in enumerate(planner.GHZ5) if mask & (1 << (index + 1))}
    return frozenset((band, channel) for band, channel in planner.channels(country)
                     if (band == "2.4" and channel <= top) or (band == "5" and channel in high))


def scope(link, country):
    """None for other radios, a bounded set for verified local Companion, empty if unverified.

    AIR children inherit their hub's transport label, but retain their own
    firmware's channel rules. A firmware version string alone is insufficient.
    A recording boundary can discard I but accept its following H. That must
    not erase the connector's proof, or admit observations across the boundary.
    """
    if link is None or link.AIR or link.transport != TRANSPORT:
        return None
    # Generic node imports also serve packages that deliberately omit Scout.
    # Only a claimed Companion connection needs its Cardputer-only profile.
    try:
        from quartermaster.nodes.scout_companion import CompanionProfile, SOURCE_COMMIT
    except ModuleNotFoundError as exc:
        if exc.name != "quartermaster.nodes.scout_companion":
            raise
        return frozenset()
    profile = getattr(link, "companion_profile", None)
    receipt = _identity_receipt(link)
    if type(profile) is not CompanionProfile or SOURCE_COMMIT != _SOURCE or not profile.valid() or \
            profile.source_commit != _SOURCE or profile.expected_factory_id != link.node_id or \
            receipt is None or not profile.matches(link.hello) or \
            (link.identity is not None and not receipt.matches(link.identity)):
        return frozenset()
    return channels(country)
