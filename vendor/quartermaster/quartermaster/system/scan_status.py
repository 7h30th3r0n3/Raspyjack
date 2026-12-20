"""Bounded Wi-Fi failure codes shared by radio workers and saved diagnostics."""

SCAN_OUTCOMES = ("completed", "aborted", "deadline", "polled", "unverified", "cancelled")

FAILURE_PHASES = frozenset({"preflight", "ownership", "reserve", "scan", "restore", "transport", "request"})
FAILURE_CATEGORIES = frozenset({"timeout", "busy", "buffers", "identity", "connection", "guard",
                                "helper", "network-manager", "permission", "io", "invalid", "unknown"})


def checked_failure(value):
    if (isinstance(value, dict) and isinstance(value.get("phase"), str) and
            isinstance(value.get("category"), str) and value["phase"] in FAILURE_PHASES and
            value["category"] in FAILURE_CATEGORIES):
        return {"phase": value["phase"], "category": value["category"]}
    return {}
