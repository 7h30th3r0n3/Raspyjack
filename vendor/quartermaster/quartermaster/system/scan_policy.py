"""Normalize Wi-Fi visit schedules without changing radio capabilities or settings."""

VISIT_MODES = ("auto", "popular", "coordinated")


def visit_mode(value):
    """Older Share channels selections retain full sweeps of coordinated shares."""
    return value if isinstance(value, str) and value in VISIT_MODES else "auto"
