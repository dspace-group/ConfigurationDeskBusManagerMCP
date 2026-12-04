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
from sources.tools._responses import error_response, success_response
from sources.utils.logger import get_logger

logger = get_logger(__name__)

_SEVERITY_ORDER = ("Error", "Warning", "Info")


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
        conflicts=page.items,
        **page.response_metadata(),
    )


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
