"""Display-only wording for optional channel priority; never starts radio work."""

import math
import re

from quartermaster.system.scan_status import checked_failure
from quartermaster.system.performance import shared_recovery_snapshot
from quartermaster.system.language import message as ui_message
from quartermaster.system.scan_policy import visit_mode


def mode_words(value):
    return {"auto": ui_message("Auto"), "popular": ui_message("Popular + full sweeps"),
            "coordinated": ui_message("Full + popular (2 USB)")}[visit_mode(value)]


def mode_help(value):
    return {"auto": ui_message("Split enabled channels between eligible radios. Each radio scans its full assigned share."),
            "popular": ui_message("Revisit learned channels within each USB share, with regular full sweeps of that share."),
            "coordinated": ui_message("With two eligible USB radios, one revisits learned channels. Others scan their full shares.")}[visit_mode(value)]


def state_words(state):
    state = state if isinstance(state, str) else ""
    return {"off": ui_message("Auto"), "no-history": ui_message("No usable history"),
            "incompatible": ui_message("Deep scan") + " / " + ui_message("Direct scans") + ": " + ui_message("Off"),
            "no-adapter": ui_message("No eligible USB adapter"), "pending": ui_message("Waiting"),
            "active": ui_message("Scanning"), "failed": ui_message("Unavailable"),
            "stopped": ui_message("Stopped")}.get(state, ui_message("Unavailable"))


def phase_words(state):
    if state.get("policy") == "shared":
        if state.get("state") == "incompatible":
            return ui_message("Independent scanning")
        recovering = recovery_words(state)
        if recovering:
            return recovering
        if state.get("state") == "active" and state.get("phase") == "independent":
            return ui_message("Independent scanning")
        if shared_applied(state) and state["uncovered_channels"]:
            return ui_message("Some channels unavailable")
        if state.get("state") == "active" and state.get("phase") == "shared" and \
                state.get("independent_count_known", True) is not True:
            return ui_message("Independent radio status unknown")
        if shared_ready(state):
            if state["participant_count"] == 0 and not state["independent_participant_count"]:
                return ui_message("Scanning")
            return (ui_message("Some radios scan independently") if state["independent_participant_count"] else
                    ui_message("Channels shared"))
        if state.get("state") in ("pending", "active", "failed"):
            return {"preparing": ui_message("Preparing shared scans"),
                    "expanding": ui_message("Expanding coverage"),
                    "settling": ui_message("Applying channel shares"),
                    "recovering": ui_message("Reassigning channels"),
                    "restoring": ui_message("Restoring radio ownership"),
                    "ordinary": ui_message("Independent scans restored") if shared_restored(state) else ui_message("Waiting")}.get(
                        state.get("phase") if isinstance(state.get("phase"), str) else "", ui_message("Waiting"))
        return state_words(state.get("state"))
    if state.get("state") != "active":
        if state.get("policy") == "coordinated" and state.get("state") == "pending":
            if state.get("reason") == "Waiting for two eligible USB adapters":
                return ui_message("Needs two eligible USB adapters")
            if state.get("reason") == "Waiting for completed full USB scans":
                return ui_message("Waiting for completed full USB scans")
        return state_words(state.get("state"))
    phase = state.get("phase")
    phase = phase if isinstance(phase, str) else ""
    return {"full": ui_message("Full sweep"), "priority": ui_message("Priority sweep")}.get(
        phase, ui_message("Scanning"))


def shared_applied(state):
    """Validate a settled plan without confusing it with complete coverage."""
    count, fixed, generation, independent = (state.get("participant_count"), state.get("fixed_participant_count"),
                                             state.get("generation"), state.get("independent_participant_count"))
    return (state.get("policy") == "shared" and state.get("state") == "active" and
            state.get("phase") == "shared" and type(state.get("uncovered_channels")) is int and
            0 <= state["uncovered_channels"] <= 512 and type(count) is int and 0 <= count <= 32 and
            type(fixed) is int and 0 <= fixed <= 32 and type(generation) is int and 1 <= generation <= 2_147_483_647 and
            (count + fixed > 0 or state["uncovered_channels"] > 0) and
            type(independent) is int and 0 <= independent <= 64 and
            state.get("independent_count_known", True) is True)


def shared_ready(state):
    """A staged or incomplete assignment is never displayed as full sharing."""
    return shared_applied(state) and state["uncovered_channels"] == 0


def shared_restored(state):
    return (state.get("policy") == "shared" and state.get("state") == "failed" and
            state.get("phase") == "ordinary" and state.get("ordinary_restored") is True)


def recovery_reason(state):
    code = shared_recovery_snapshot(state).get("reason_code")
    return {"handoff-timeout": ui_message("Channel handoff timed out"),
            "node-expired": ui_message("Node status expired"),
            "scope-changed": ui_message("Allowed channels changed"),
            "ownership-timeout": ui_message("Radio restoration timed out"),
            "inventory-unavailable": ui_message("Radio list unavailable"),
            "scan-failed": ui_message("Scan did not complete"),
            "plan-rejected": ui_message("Node plan rejected"),
            "invalid-receipt": ui_message("Invalid scan confirmation"),
            "invalid-plan": ui_message("Invalid channel assignment"),
            "capacity-limit": ui_message("Sharing limit reached"),
            "owner-changed": ui_message("Recording changed"),
            "retry-exhausted": ui_message("Sharing retries exhausted")}.get(code, "")


def recovery_words(state):
    if state.get("state") not in ("pending", "failed"):
        return ""
    recovery = shared_recovery_snapshot(state)
    phase = recovery.get("recovery_state")
    if phase == "backoff" and "recovery_remaining_seconds" in recovery:
        return ui_message("Retry in %d s") % math.ceil(recovery["recovery_remaining_seconds"])
    return {"restoring": ui_message("Restoring radio ownership"),
            "stabilizing": ui_message("Waiting for stable radios"),
            "backoff": ui_message("Waiting"),
            "retrying": ui_message("Reassigning channels"),
            "exhausted": ui_message("Sharing retries exhausted"),
            "terminal": ui_message("Automatic regrouping stopped")}.get(phase, "")


def recovery_badge(state):
    """Short status for the existing Hardware card; details retain the cause."""
    if not recovery_words(state):
        return ""
    phase = shared_recovery_snapshot(state).get("recovery_state")
    if phase == "backoff":
        return recovery_words(state)
    if phase in ("exhausted", "terminal"):
        return ui_message("Independent scans restored") if shared_restored(state) else ui_message("Paused")
    return ui_message("Waiting") if phase == "stabilizing" else ui_message("Recovery")


def full_age(state):
    age = state.get("full_age_seconds")
    if type(age) in (int, float) and 0 <= age <= 31_536_000 and math.isfinite(age):
        return "%d s" % age
    return ui_message("Waiting")


def hardware_detail(state):
    failure = checked_failure({"phase": state.get("failure_phase"), "category": state.get("failure_category")})
    if state.get("policy") == "shared":
        if state.get("state") == "incompatible":
            return ui_message("Deep scan") + " / " + ui_message("Direct scans") + ": " + ui_message("On")
        if recovery_words(state):
            return recovery_reason(state) or recovery_words(state)
        if shared_applied(state) and state["uncovered_channels"]:
            return ui_message("Unassigned channels") + ": %d" % state["uncovered_channels"]
        if shared_restored(state) and failure:
            return ui_message("Independent scans restored: %s / %s") % (failure["phase"], failure["category"])
        if shared_ready(state):
            if state["independent_participant_count"]:
                return ui_message("Some radios scan independently")
            if state["participant_count"] == 0:
                return ui_message("Internal radios") + ": %d" % state["fixed_participant_count"]
            return ui_message("Shared radios: %d") % state["participant_count"]
        return phase_words(state)
    if failure:
        restored = (state.get("reason") == "Popular channels unavailable; ordinary scans restored" or
                    state.get("policy") == "coordinated" and state.get("state") == "failed" and
                    state.get("ordinary_restored") is True)
        if restored:
            return ui_message("Auto restored: %s / %s") % (failure["phase"], failure["category"])
        return ui_message("Failure: %s / %s") % (failure["phase"], failure["category"])
    if state.get("reason") == "Preparing popular channels; ordinary scans continue":
        return ui_message("Preparing; ordinary scans continue")
    if state.get("policy") == "coordinated":
        if state.get("state") != "active":
            return phase_words(state)
        anchor, popular = state.get("anchor_interface"), state.get("interface")
        if (not all(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", name)
                    for name in (anchor, popular)) or anchor == popular):
            return ui_message("Unavailable")
        return ui_message("Full: %s; popular: %s") % (anchor, popular)
    count = state.get("history_channels", 0)
    count = count if type(count) is int and 0 <= count <= 1_000_000 else 0
    return ui_message("%d learned; full %s") % (count, full_age(state))
