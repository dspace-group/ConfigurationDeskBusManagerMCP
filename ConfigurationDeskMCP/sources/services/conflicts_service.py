# -*- coding: utf-8 -*-
"""Conflicts service built on the ConfigurationDesk Conflicts API (ConflictManager).

The legacy XML-based ``check_conflicts`` in ``working_view_service`` remains the
fallback for ConfigurationDesk releases without the Conflicts API.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

from configurationdesk_com_bridge import dispatch, get_connection
from configurationdesk_com_bridge.domains import conflicts_com
from configurationdesk_com_bridge.errors import BridgeError

from sources.models.envelope_builder import tool_error_result
from sources.services._pagination import DEFAULT_PAGE_LIMIT, paginate
from sources.tools._responses import error_response, success_response, unverified_response
from sources.utils.logger import get_logger

logger = get_logger(__name__)

_SEVERITY_ORDER = ("Error", "Warning", "Info")

DEFAULT_DETAILS_LIMIT = 20
MAX_DETAILS_LIMIT = 100

_NO_SUGGESTION_NEXT_ACTION = (
    "Do NOT retry without a value. 1) Read details.description first. If it is empty "
    "(description_error is set), look up the remedy instead: if a dSPACE documentation tool is "
    "available, search the 'ConfigurationDesk Conflicts' documentation for the conflict name and "
    "read its 'Remedy' section; otherwise use the returned details (affected object and role, "
    "property, current value, additional details). "
    "2) Map the remedy to existing tools: when the remedy is to set or assign a value of this "
    "property or relation, call `solve_conflict` again with value set to that value or to the "
    "name/path of the object to assign (create the object first with the owning domain tool if "
    "it does not exist); otherwise use the owning domain tool. 3) If no tool can carry out the "
    "remedy, tell the user what the remedy is and that it must be done manually in "
    "ConfigurationDesk."
)


async def get_conflicts_snapshot(offset: int = 0, limit: int = DEFAULT_PAGE_LIMIT) -> str:
    try:
        conn = get_connection()
        snapshot = await dispatch(conflicts_com.read_conflicts_snapshot, conn, reconnect=False)
    except BridgeError as exc:
        if exc.error_code == conflicts_com.CONFLICT_API_UNAVAILABLE:
            return _api_unavailable_response(exc)
        return tool_error_result(exc)
    except Exception as e:
        logger.exception("Error taking conflicts snapshot")
        return error_response(str(e), transient=False)

    conflicts = assign_conflict_ids(snapshot["conflicts"])
    page = paginate(conflicts, offset=offset, limit=limit)
    return success_response(
        snapshot_time_utc=snapshot["creation_time_utc"],
        severity_counts=_severity_counts(conflicts),
        context_set_counts=dict(sorted(Counter(c["context_set"] for c in conflicts).items())),
        conflicts=page.items,
        **page.response_metadata(),
    )


async def get_conflict_details(
    name: str | None = None,
    context_path: str | None = None,
    property_name: str | None = None,
    limit: int = DEFAULT_DETAILS_LIMIT,
) -> str:
    criteria = _criteria(name, context_path, property_name)
    if not any(criteria.values()):
        return error_response(
            "Specify at least one of name, context_path, or property to select conflicts.",
            transient=False,
            error_code="INVALID_INPUT",
            next_action=(
                "Call `get_conflicts_snapshot` to see the conflicts, then pass the conflict name, "
                "context path, or property as shown there."
            ),
        )

    def matches(conflict: dict[str, Any]) -> bool:
        return _matches(conflict, criteria)

    try:
        conn = get_connection()
        snapshot = await dispatch(
            conflicts_com.read_conflicts_snapshot, conn, matches, limit, reconnect=False
        )
    except BridgeError as exc:
        if exc.error_code == conflicts_com.CONFLICT_API_UNAVAILABLE:
            return _api_unavailable_response(exc)
        return tool_error_result(exc)
    except Exception as e:
        logger.exception("Error reading conflict details")
        return error_response(str(e), transient=False)

    conflicts = assign_conflict_ids(snapshot["conflicts"])
    match_count = sum(1 for conflict in conflicts if matches(conflict))
    if match_count == 0:
        return _not_found_response(
            _describe_criteria(name, context_path, property_name), snapshot, len(conflicts)
        )

    detailed = [
        {**{k: v for k, v in conflict.items() if k != "details"}, **conflict["details"]}
        for conflict in conflicts
        if "details" in conflict
    ]
    return success_response(
        snapshot_time_utc=snapshot["creation_time_utc"],
        match_count=match_count,
        returned_count=len(detailed),
        truncated=len(detailed) < match_count,
        conflicts=detailed,
    )


async def solve_conflict(
    conflict_id: str | None = None,
    name: str | None = None,
    context_path: str | None = None,
    property_name: str | None = None,
    value: bool | int | float | str | None = None,
) -> str:
    """Apply a suggested (or given) value to one conflict and verify it is resolved."""
    criteria = _criteria(name, context_path, property_name)
    conflict_id = (conflict_id or "").strip()
    if not conflict_id and not any(criteria.values()):
        return error_response(
            "Specify conflict_id, or at least one of name, context_path, or property.",
            transient=False,
            error_code="INVALID_INPUT",
            next_action=(
                "Call `get_conflicts_snapshot` to see the conflicts, then select one by its name, "
                "context path, or property."
            ),
        )

    try:
        conn = get_connection()
        before = await dispatch(conflicts_com.read_conflicts_snapshot, conn, reconnect=False)
        before_conflicts = assign_conflict_ids(before["conflicts"])

        if conflict_id:
            targets = [c for c in before_conflicts if c["conflict_id"] == conflict_id]
            selection = f"conflict_id '{conflict_id}'"
        else:
            targets = [c for c in before_conflicts if _matches(c, criteria)]
            selection = _describe_criteria(name, context_path, property_name)
        if not targets:
            return _not_found_response(selection, before, len(before_conflicts))
        if len(targets) > 1:
            return error_response(
                f"{len(targets)} conflicts match {selection}; solve_conflict changes exactly one.",
                transient=False,
                error_code="AMBIGUOUS_CONFLICT",
                next_action=(
                    "Narrow the selection with context_path or property, or pass the conflict_id "
                    "of one candidate."
                ),
                candidates=[_public_summary(c) for c in targets],
            )

        target = targets[0]
        identity = _identity(target)
        occurrence = sum(
            1 for c in before_conflicts[: target["index"] + 1] if _identity(c) == identity
        )
        result = await dispatch(
            conflicts_com.apply_conflict_value,
            conn,
            dict(zip(conflicts_com.IDENTITY_FIELDS, identity)),
            occurrence,
            lambda details: choose_value(details["suggested_values"], value, details),
        )
    except BridgeError as exc:
        if exc.error_code == conflicts_com.CONFLICT_API_UNAVAILABLE:
            return _api_unavailable_response(exc)
        return tool_error_result(exc)
    except Exception as e:
        logger.exception("Error solving conflict")
        return error_response(str(e), transient=False)

    conflict = _public_summary(target)
    if not result["found"]:
        return _not_found_response(selection, before, len(before_conflicts))
    if not result["applied"]:
        details = _details_only(result)
        if "object_candidates" in result:
            found = result["object_candidate_count"]
            if found == 0:
                return error_response(
                    f"No object named '{result['object_name']}' was found to assign.",
                    transient=False,
                    error_code="OBJECT_NOT_FOUND",
                    next_action=(
                        "Do NOT retry with the same name. Check the object name with "
                        "`list_configuration` or the hardware tools; if the object does not exist "
                        "yet, create it with the owning domain tool first, then call "
                        "`solve_conflict` again."
                    ),
                    conflict=conflict,
                    details=details,
                )
            return error_response(
                f"{found} objects match '{result['object_name']}'; solve_conflict assigns exactly "
                "one.",
                transient=False,
                error_code="AMBIGUOUS_OBJECT",
                next_action=(
                    "Ask the user which object is meant, then call `solve_conflict` again with "
                    "that candidate's path as value."
                ),
                conflict=conflict,
                object_candidates=result["object_candidates"],
                details=details,
            )
        if "apply_error" in result:
            return error_response(
                f"ConfigurationDesk rejected the value: {result['apply_error']}",
                transient=False,
                error_code="APPLY_FAILED",
                next_action=(
                    "Do NOT retry with the same value. Review the conflict details, then choose "
                    "another suggested value or resolve the conflict with the owning domain tool."
                ),
                conflict=conflict,
                attempted_value=result["attempted_value"],
                details=details,
            )
        return error_response(
            result["reason"],
            transient=False,
            error_code="NO_SUGGESTED_VALUE",
            next_action=_NO_SUGGESTION_NEXT_ACTION,
            conflict=conflict,
            details=details,
        )

    applied = {
        "conflict": conflict,
        "previous_value": result["current_value"],
        "applied_value": result["applied_value"],
    }
    before_counts = Counter(_identity(c) for c in before_conflicts)
    try:
        after = await dispatch(
            conflicts_com.read_conflicts_snapshot,
            conn,
            lambda c: _identity(c) not in before_counts,
            MAX_DETAILS_LIMIT,
            reconnect=False,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Error verifying solved conflict")
        return unverified_response(
            message=(
                "The value was applied, but the follow-up conflicts snapshot failed, so the "
                "result could not be verified."
            ),
            verification_error=str(exc),
            next_action="Call `get_conflicts_snapshot` to check whether the conflict is gone.",
            **applied,
        )

    after_conflicts = assign_conflict_ids(after["conflicts"])
    after_counts = Counter(_identity(c) for c in after_conflicts)
    resolved = after_counts[identity] < before_counts[identity]
    new_conflicts = [
        _assess_new_conflict(c, target, result["current_value"])
        for c in _added(after_conflicts, before_counts)
    ]
    other_resolved = sum((before_counts - after_counts).values()) - (1 if resolved else 0)
    outcome = {
        **applied,
        "snapshot_time_utc": after["creation_time_utc"],
        "remaining_count": len(after_conflicts),
        "other_resolved_count": other_resolved,
        "new_conflicts": new_conflicts,
    }
    if not resolved:
        return error_response(
            "The value was applied, but the conflict is still reported.",
            transient=False,
            error_code="CONFLICT_NOT_RESOLVED",
            next_action=(
                "Do NOT apply the same value again. Call `get_conflict_details` for this conflict "
                "and choose another fix; call `undo` if the applied change should be reverted."
            ),
            **outcome,
        )
    if not new_conflicts:
        return success_response(message="Conflict resolved.", verified=True, **outcome)
    return success_response(
        message=f"Conflict resolved; the change caused {len(new_conflicts)} new conflict(s).",
        verified=True,
        next_action=(
            "Solve each entry in new_conflicts now: call `solve_conflict` with its name, "
            "context_path, and property (or handle NO_SUGGESTED_VALUE as instructed). Skip "
            "entries with would_undo_this_change=true: applying their suggestion restores the "
            "value just replaced and brings this conflict back, so tell the user about the "
            "trade-off instead. Never solve the same conflict twice in one run."
        ),
        **outcome,
    )


def _assess_new_conflict(
    conflict: dict[str, Any], solved: dict[str, Any], previous_value: Any
) -> dict[str, Any]:
    """Summarize a conflict caused by a change and flag a suggestion that would undo it."""
    summary = _public_summary(conflict)
    details = conflict.get("details")
    if details is None:
        return summary
    choice = choose_value(details["suggested_values"], None, details)
    summary["solvable_by_suggestion"] = "suggestion_index" in choice
    summary["would_undo_this_change"] = (
        "suggestion_index" in choice
        and conflict["context_path"] == solved["context_path"]
        and conflict["property"] == solved["property"]
        and details["suggested_values"][choice["suggestion_index"]]["value"] == previous_value
    )
    return summary


_RATING_PRIORITY = {"Preferred": 0, "Acceptable": 1}


def choose_value(
    suggestions: list[dict[str, Any]],
    value: bool | int | float | str | None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pick what to apply: the given value, or the best applicable suggestion.

    Suggestions that could not be read, have no value, or are rated Avoid are
    never applied automatically. A text value for a setting that holds objects is
    resolved to the object with that name or path.
    """
    readable = [
        (index, s)
        for index, s in enumerate(suggestions)
        if "read_error" not in s and s["value"] is not None
    ]
    if value is not None:
        for index, suggestion in readable:
            if _same_value(suggestion["value"], value):
                return {"suggestion_index": index}
        if isinstance(value, str):
            if _holds_objects(details or {}, suggestions):
                return {"object_name": value}
            return {"value": value, "or_object": True}
        return {"value": value}

    usable = [
        (_RATING_PRIORITY.get(s["rating"], len(_RATING_PRIORITY)), index)
        for index, s in readable
        if s["rating"] != "Avoid"
    ]
    if usable:
        return {"suggestion_index": min(usable)[1]}
    if not suggestions:
        return {"reason": "The conflict has no suggested value."}

    skipped = Counter(
        "could not be read"
        if "read_error" in s
        else "have no value"
        if s["value"] is None
        else "are rated 'Avoid'"
        for s in suggestions
    )
    reasons = ", ".join(f"{count} {why}" for why, count in skipped.items())
    return {
        "reason": (
            f"None of the {len(suggestions)} suggested value(s) can be applied automatically "
            f"({reasons}). Pass a value explicitly only if the user accepts it."
        )
    }


def _holds_objects(details: dict[str, Any], suggestions: list[dict[str, Any]]) -> bool:
    if str(details.get("value_type", "")).startswith("ICaDataObject"):
        return True
    if isinstance(details.get("current_value"), (dict, list)):
        return True
    return any(isinstance(s.get("value"), dict) for s in suggestions)


def _same_value(suggested: Any, wanted: bool | int | float | str) -> bool:
    if isinstance(suggested, dict):
        names = {_normalize(suggested.get("name")), _normalize(suggested.get("path"))}
        return _normalize(wanted) in names
    if isinstance(wanted, str) or isinstance(suggested, str):
        return _normalize(suggested) == _normalize(wanted)
    if isinstance(wanted, bool) != isinstance(suggested, bool):
        return False
    return suggested == wanted


def _identity(conflict: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(conflict[field] for field in conflicts_com.IDENTITY_FIELDS)


def _added(
    after_conflicts: list[dict[str, Any]], before_counts: Counter[tuple[Any, ...]]
) -> list[dict[str, Any]]:
    remaining = Counter(before_counts)
    added = []
    for conflict in after_conflicts:
        identity = _identity(conflict)
        if remaining[identity] > 0:
            remaining[identity] -= 1
        else:
            added.append(conflict)
    return added


def _public_summary(conflict: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in conflict.items() if k not in ("index", "details")}


def _details_only(result: dict[str, Any]) -> dict[str, Any]:
    skip = {
        "found",
        "applied",
        "reason",
        "apply_error",
        "attempted_value",
        "applied_value",
        "object_name",
        "object_candidates",
        "object_candidate_count",
    }
    return {k: v for k, v in result.items() if k not in skip}


def _not_found_response(selection: str, snapshot: dict[str, Any], total: int) -> str:
    return error_response(
        f"No conflict matches {selection} in the snapshot of {snapshot['creation_time_utc']} "
        f"({total} conflict(s) in total).",
        transient=False,
        error_code="CONFLICT_NOT_FOUND",
        next_action=(
            "Call `get_conflicts_snapshot` to list the current conflicts. The conflict may "
            "already be resolved."
        ),
    )


def _criteria(
    name: str | None, context_path: str | None, property_name: str | None
) -> dict[str, str]:
    return {
        "name": _normalize(name),
        "context_path": _normalize(context_path),
        "property": _normalize(property_name),
    }


def _matches(conflict: dict[str, Any], criteria: dict[str, str]) -> bool:
    return all(
        not wanted or wanted in _normalize(conflict[field]) for field, wanted in criteria.items()
    )


def _normalize(value: Any) -> str:
    # Keep False and 0 distinguishable from "no value" when matching values.
    return " ".join(("" if value is None else str(value)).split()).casefold()


def _describe_criteria(
    name: str | None, context_path: str | None, property_name: str | None
) -> str:
    parts = [
        f"{label} '{value}'"
        for label, value in (
            ("name", name),
            ("context path", context_path),
            ("property", property_name),
        )
        if value
    ]
    return " and ".join(parts)


def assign_conflict_ids(conflicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give each conflicting setting an ID derived from its identity.

    Snapshot indexes shift whenever conflicts appear or disappear, so the ID is
    derived from the conflict type, context set, context path, and affected
    property, and stays the same across snapshots while the conflict exists.
    Identical keys within one snapshot are disambiguated by their order of
    occurrence (``-2``, ``-3``, ...); those suffixes shift when an earlier
    identical conflict disappears.
    """
    seen: Counter[str] = Counter()
    result = []
    for conflict in conflicts:
        key = json.dumps(
            [
                conflict["type"],
                conflict["context_set"],
                conflict["context_path"],
                conflict["property"],
            ],
            ensure_ascii=False,
        )
        base_id = "c-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]  # noqa: S324
        seen[base_id] += 1
        conflict_id = base_id if seen[base_id] == 1 else f"{base_id}-{seen[base_id]}"
        result.append({"conflict_id": conflict_id, **conflict})
    return result


def _severity_counts(conflicts: list[dict[str, Any]]) -> dict[str, int]:
    counts = Counter(conflict["severity"] for conflict in conflicts)
    ordered = {severity: counts.pop(severity, 0) for severity in _SEVERITY_ORDER}
    ordered.update(sorted(counts.items()))
    return ordered


def _api_unavailable_response(exc: BridgeError) -> str:
    return error_response(
        str(exc),
        transient=False,
        error_code=exc.error_code,
        recovery_hint=exc.recovery_hint,
        next_action=(
            "Do NOT retry. Call `check_conflicts`, which reads conflicts through the "
            "XML export supported by older ConfigurationDesk releases."
        ),
    )


DEFAULT_MAX_CHANGES = 50
MAX_MAX_CHANGES = 200
_SOLVE_ALL_DETAILS = 500


async def solve_all_conflicts(max_changes: int = DEFAULT_MAX_CHANGES) -> str:
    """Apply suggested values until no conflict with an applicable suggestion is left.

    Conflicts created by earlier changes are picked up in later rounds. Loops are
    prevented by attempting each conflict at most once and by never applying a
    suggestion that restores a value this run already replaced.

    Attempts are tracked per identity rather than per conflict_id, because the
    occurrence suffix of identical conflicts shifts when one of them is solved.
    An identity is attempted at most as often as it occurred at once in any
    snapshot, and occurrences that failed are not targeted again.
    """
    conn = get_connection()
    attempts: Counter[tuple[Any, ...]] = Counter()
    peak: Counter[tuple[Any, ...]] = Counter()
    original_values: dict[tuple[str, str], Any] = {}
    failures: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    solved: list[dict[str, Any]] = []
    changes = 0

    async def snapshot() -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = await dispatch(
            conflicts_com.read_conflicts_snapshot,
            conn,
            lambda c: c["suggested_value_count"] > 0,
            _SOLVE_ALL_DETAILS,
            reconnect=False,
        )
        conflicts = assign_conflict_ids(raw["conflicts"])
        for identity, count in Counter(_identity(c) for c in conflicts).items():
            peak[identity] = max(peak[identity], count)
        return raw, conflicts

    try:
        first, current = await snapshot()
        initial = current
        while changes < max_changes:
            target = _next_solve_all_target(current, attempts, peak, failures, original_values)
            if target is None:
                break
            conflict, occurrence = target
            identity = _identity(conflict)
            attempts[identity] += 1
            result = await dispatch(
                conflicts_com.apply_conflict_value,
                conn,
                dict(zip(conflicts_com.IDENTITY_FIELDS, identity)),
                occurrence,
                lambda details: choose_value(details["suggested_values"], None, details),
            )
            if not result.get("applied"):
                failures.setdefault(identity, []).append(
                    {
                        "conflict": _public_summary(conflict),
                        "reason": result.get("apply_error") or result.get("reason") or "not found",
                    }
                )
                _, current = await snapshot()
                continue

            changes += 1
            key = (conflict["context_path"], conflict["property"])
            original_values.setdefault(key, result["current_value"])
            before_counts = Counter(_identity(c) for c in current)
            _, current = await snapshot()
            after_counts = Counter(_identity(c) for c in current)
            entry = {
                "conflict": _public_summary(conflict),
                "previous_value": result["current_value"],
                "applied_value": result["applied_value"],
            }
            if after_counts[identity] < before_counts[identity]:
                solved.append(entry)
            else:
                failures.setdefault(identity, []).append(
                    {
                        **entry,
                        "reason": "The value was applied, but the conflict is still reported.",
                    }
                )
    except BridgeError as exc:
        if exc.error_code == conflicts_com.CONFLICT_API_UNAVAILABLE:
            return _api_unavailable_response(exc)
        if not solved and not failures:
            return tool_error_result(exc)
        return _partial_solve_all_response(str(exc), solved, failures)
    except Exception as e:
        logger.exception("Error solving all conflicts")
        if not solved and not failures:
            return error_response(str(e), transient=False)
        return _partial_solve_all_response(str(e), solved, failures)

    initial_counts = Counter(_identity(c) for c in initial)
    unsolved = _unsolved_entries(current, attempts, peak, failures, original_values)
    created = [_public_summary(c) for c in _added(current, initial_counts)]
    without_suggestion = sum(1 for u in unsolved if u["reason_code"] == "NO_SUGGESTED_VALUE")
    next_action = (
        "Report the result to the user grouped by context set. "
        + (
            f"For the {without_suggestion} conflict(s) with reason_code NO_SUGGESTED_VALUE, "
            "read each conflict's description (get_conflict_details) and, if it is empty, look "
            "up its remedy in the 'ConfigurationDesk Conflicts' documentation; carry it out with "
            "`solve_conflict` and an explicit value or the owning domain tool, or tell the user "
            "the remedy. "
            if without_suggestion
            else ""
        )
        + "Conflicts with reason_code WOULD_UNDO_CHANGE are trade-offs: explain them to the user "
        "instead of applying their suggestion."
        + (
            " Conflicts with reason_code NOT_ATTEMPTED still have an applicable suggestion: "
            "call `solve_all_conflicts` again if max_changes was reached, otherwise solve them "
            "with `solve_conflict` only after confirming with the user."
            if any(u["reason_code"] == "NOT_ATTEMPTED" for u in unsolved)
            else ""
        )
    )
    return success_response(
        message=(
            f"Applied {changes} change(s); {len(solved)} conflict(s) solved, "
            f"{len(current)} remaining."
        ),
        verified=True,
        snapshot_time_utc_before=first["creation_time_utc"],
        initial_count=len(initial),
        remaining_count=len(current),
        changes_applied=changes,
        max_changes_reached=changes >= max_changes,
        solved=solved,
        created_during_run=created,
        unsolved=unsolved,
        next_action=next_action,
    )


def _next_solve_all_target(
    conflicts: list[dict[str, Any]],
    attempts: Counter[tuple[Any, ...]],
    peak: Counter[tuple[Any, ...]],
    failures: dict[tuple[Any, ...], list[dict[str, Any]]],
    original_values: dict[tuple[str, str], Any],
) -> tuple[dict[str, Any], int] | None:
    """Return the first eligible conflict with an applicable suggestion and its occurrence."""
    seen: Counter[tuple[Any, ...]] = Counter()
    for conflict in conflicts:
        identity = _identity(conflict)
        seen[identity] += 1
        # Failed occurrences stay in front of their identical siblings, so skip them.
        if attempts[identity] >= peak[identity] or seen[identity] <= len(
            failures.get(identity, ())
        ):
            continue
        suggestion = _applicable_suggestion(conflict)
        if suggestion is None or _restores_replaced_value(conflict, suggestion, original_values):
            continue
        return conflict, seen[identity]
    return None


def _applicable_suggestion(conflict: dict[str, Any]) -> dict[str, Any] | None:
    details = conflict.get("details")
    if details is None:
        return None
    choice = choose_value(details["suggested_values"], None, details)
    if "suggestion_index" not in choice:
        return None
    return details["suggested_values"][choice["suggestion_index"]]


def _restores_replaced_value(
    conflict: dict[str, Any],
    suggestion: dict[str, Any],
    original_values: dict[tuple[str, str], Any],
) -> bool:
    key = (conflict["context_path"], conflict["property"])
    return key in original_values and suggestion["value"] == original_values[key]


def _unsolved_entries(
    conflicts: list[dict[str, Any]],
    attempts: Counter[tuple[Any, ...]],
    peak: Counter[tuple[Any, ...]],
    failures: dict[tuple[Any, ...], list[dict[str, Any]]],
    original_values: dict[tuple[str, str], Any],
) -> list[dict[str, Any]]:
    seen: Counter[tuple[Any, ...]] = Counter()
    entries = []
    for conflict in conflicts:
        identity = _identity(conflict)
        seen[identity] += 1
        entry = _public_summary(conflict)
        identity_failures = failures.get(identity, [])
        suggestion = _applicable_suggestion(conflict)
        if seen[identity] <= len(identity_failures):
            entry["reason_code"] = "APPLY_FAILED"
            entry["reason"] = identity_failures[seen[identity] - 1]["reason"]
        elif suggestion is None:
            entry["reason_code"] = "NO_SUGGESTED_VALUE"
            if "details" in conflict:
                details = conflict["details"]
                entry["reason"] = choose_value(details["suggested_values"], None, details).get(
                    "reason", ""
                )
            else:
                entry["reason"] = "The conflict has no suggested value."
        elif _restores_replaced_value(conflict, suggestion, original_values):
            entry["reason_code"] = "WOULD_UNDO_CHANGE"
            entry["reason"] = (
                "Its suggestion restores a value this run replaced to solve another conflict."
            )
        else:
            entry["reason_code"] = "NOT_ATTEMPTED"
            entry["reason"] = (
                "It was already solved once in this run and came back; it is not attempted "
                "again to avoid a loop."
                if attempts[identity] >= peak[identity]
                else "max_changes was reached before it was attempted."
            )
        entries.append(entry)
    return entries


def _partial_solve_all_response(
    message: str,
    solved: list[dict[str, Any]],
    failures: dict[tuple[Any, ...], list[dict[str, Any]]],
) -> str:
    return error_response(
        f"solve_all_conflicts stopped after an error: {message}",
        transient=False,
        error_code="SOLVE_ALL_INTERRUPTED",
        next_action=(
            "Changes listed in solved were applied. Call `get_conflicts_snapshot` to see the "
            "current state before continuing."
        ),
        solved=solved,
        failed=[failure for entries in failures.values() for failure in entries],
    )
