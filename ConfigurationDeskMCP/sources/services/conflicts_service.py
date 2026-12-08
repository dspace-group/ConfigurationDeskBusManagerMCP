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
            lambda details: choose_value(details["suggested_values"], value),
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
            next_action=(
                "Do NOT retry. Use the conflict details (affected object, property, additional "
                "details, description) to resolve the conflict with the owning domain tool. If "
                "no tool can resolve it, tell the user why the conflict cannot be solved "
                "automatically."
            ),
            conflict=conflict,
            details=details,
        )

    applied = {
        "conflict": conflict,
        "previous_value": result["current_value"],
        "applied_value": result["applied_value"],
    }
    try:
        after = await dispatch(conflicts_com.read_conflicts_snapshot, conn, reconnect=False)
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
    before_counts = Counter(_identity(c) for c in before_conflicts)
    after_counts = Counter(_identity(c) for c in after_conflicts)
    resolved = after_counts[identity] < before_counts[identity]
    new_conflicts = _added(after_conflicts, before_counts)
    other_resolved = sum((before_counts - after_counts).values()) - (1 if resolved else 0)
    outcome = {
        **applied,
        "snapshot_time_utc": after["creation_time_utc"],
        "remaining_count": len(after_conflicts),
        "other_resolved_count": other_resolved,
        "new_conflicts": [_public_summary(c) for c in new_conflicts],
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
    return success_response(message="Conflict resolved.", verified=True, **outcome)


_RATING_PRIORITY = {"Preferred": 0, "Acceptable": 1}


def choose_value(
    suggestions: list[dict[str, Any]], value: bool | int | float | str | None
) -> dict[str, Any]:
    """Pick what to apply: the given value, or the best applicable suggestion.

    Suggestions that could not be read, have no value, or are rated Avoid are
    never applied automatically.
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
    skip = {"found", "applied", "reason", "apply_error", "attempted_value", "applied_value"}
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
    return " ".join(str(value or "").split()).casefold()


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
    """Give each conflicting setting an ID that stays the same across snapshots while it exists.

    Snapshot indexes shift whenever conflicts appear or disappear, so the ID is
    derived from the conflict type, context set, context path, and affected
    property. Identical keys within one snapshot are disambiguated by their
    order of occurrence.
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
