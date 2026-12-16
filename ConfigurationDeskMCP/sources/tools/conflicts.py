# -*- coding: utf-8 -*-
"""Conflict tools based on the ConfigurationDesk Conflicts API (ConflictManager)."""

from typing import Annotated

from pydantic import Field

from sources.models.property_values import StrictPropertyValue
from sources.server.app import mcp
from sources.server.preconditions import with_preconditions
from sources.services._pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT
from sources.services import conflicts_service as svc


# Shared guidance for presenting conflicts the way the Conflicts Viewer groups them.
_PRESENTATION_RULES = (
    " WHEN REPORTING TO THE USER: group the conflicts by context_set and name the group for "
    "each conflict (the Conflicts Viewer groups conflicts by context set, e.g. "
    "ApplicationAndTaskModeling). Do NOT show conflict_id, index, or type: they are internal "
    "references for follow-up tool calls and do not appear in the ConfigurationDesk UI. "
    "Identify conflicts by name, context_path, and property instead."
)


@mcp.tool(
    name="get_conflicts_snapshot",
    description=(
        "Take a snapshot of all conflicts in the active application through the ConfigurationDesk "
        "Conflicts API (ConflictManager, ConfigurationDesk 2026-B or later). Returns "
        "snapshot_time_utc, count (total number of conflicting settings), severity_counts, "
        "context_set_counts (conflicts per context set), and a page of conflicts. Each conflict has conflict_id, name, type, context_set, context_path "
        "(slash-delimited path under the context set), property (affected property or relation; "
        "empty if none), severity (Error, Warning, Info), effects (e.g. AbortBuild), and "
        "suggested_value_count. conflict_id stays the same across snapshots while the conflict "
        "exists (identical conflicts get suffixes -2, -3, ... that shift when an earlier one is "
        "solved); snapshot indexes do not. Results are paginated; call again with next_offset to "
        "retrieve later pages. If error_code is CONFLICT_API_UNAVAILABLE, do NOT retry: call "
        "check_conflicts instead." + _PRESENTATION_RULES
    ),
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application")
async def get_conflicts_snapshot(
    offset: Annotated[
        int,
        Field(
            ge=0,
            description="Zero-based offset into conflicts. Use next_offset from the previous response.",
        ),
    ] = 0,
    limit: Annotated[
        int,
        Field(
            ge=1,
            le=MAX_PAGE_LIMIT,
            description="Maximum conflicts per page. Defaults to 100; maximum 1000.",
        ),
    ] = DEFAULT_PAGE_LIMIT,
) -> str:
    return await svc.get_conflicts_snapshot(offset, limit)


@mcp.tool(
    name="get_conflict_details",
    description=(
        "Read the details of specific conflicts through the ConfigurationDesk Conflicts API "
        "(ConfigurationDesk 2026-B or later). Select conflicts the way the user sees them in the "
        "Conflicts Viewer: by name, context_path, and/or property (each a case-insensitive "
        "partial match; at least one is required). Every matching conflict is returned with its "
        "summary plus affected_object (name, role such as 'Task', type, path), current_value, value_type, "
        "additional_details, suggested_values (value, value_type, rating Preferred/Acceptable/"
        "Avoid), and description. match_count is the total number of matches; truncated=true "
        "means more matched than limit. If error_code is CONFLICT_NOT_FOUND, call "
        "get_conflicts_snapshot to see the current conflicts. If error_code is "
        "CONFLICT_API_UNAVAILABLE, do NOT retry: call check_conflicts instead."
        + _PRESENTATION_RULES
    ),
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application")
async def get_conflict_details(
    name: Annotated[
        str | None,
        Field(
            description=(
                "Part of the conflict name as shown in the Conflicts Viewer, e.g. "
                "'No processing unit application defined'."
            ),
        ),
    ] = None,
    context_path: Annotated[
        str | None,
        Field(description="Part of the conflict's context path, e.g. 'CAN1/Frame1'."),
    ] = None,
    property: Annotated[
        str | None,
        Field(description="Part of the affected property or relation name, e.g. 'Cycle time'."),
    ] = None,
    limit: Annotated[
        int,
        Field(
            ge=1,
            le=svc.MAX_DETAILS_LIMIT,
            description=(
                f"Maximum number of matching conflicts to return. Defaults to "
                f"{svc.DEFAULT_DETAILS_LIMIT}; maximum {svc.MAX_DETAILS_LIMIT}."
            ),
        ),
    ] = svc.DEFAULT_DETAILS_LIMIT,
) -> str:
    return await svc.get_conflict_details(name, context_path, property, limit)


@mcp.tool(
    name="solve_conflict",
    description=(
        "Solve one conflict through the ConfigurationDesk Conflicts API (ConfigurationDesk "
        "2026-B or later) by applying a value to its conflicting setting. Select the conflict "
        "the way the user sees it: by name, context_path, and/or property (case-insensitive "
        "partial matches that must identify exactly one conflict), or by conflict_id from "
        "get_conflicts_snapshot / get_conflict_details. Without value, the best suggested value "
        "is applied (Preferred before Acceptable); suggestions rated Avoid, without a value, or "
        "unreadable are never applied "
        "automatically. With value, that value is applied; for a property or relation that holds "
        "objects (e.g. 'Assigned to', 'Assigned processing unit'), pass the name or path of the "
        "object to assign. A new snapshot then verifies the "
        "result: success=true and verified=true mean the conflict is gone; new_conflicts lists "
        "conflicts the change caused, each with solvable_by_suggestion and "
        "would_undo_this_change - solve them next (follow next_action), but never one whose "
        "would_undo_this_change is true. Error codes: NO_SUGGESTED_VALUE (nothing was changed; "
        "follow next_action: read details.description first, and if it is empty look up the "
        "conflict's remedy in the 'ConfigurationDesk Conflicts' "
        "documentation when a documentation tool is available, then apply it with solve_conflict "
        "and an explicit value or with the owning domain tool, or tell the user the remedy if no "
        "tool can do it), AMBIGUOUS_CONFLICT (narrow the selection), OBJECT_NOT_FOUND / "
        "AMBIGUOUS_OBJECT (the named object to assign was not found or is not unique), "
        "CONFLICT_NOT_FOUND, APPLY_FAILED, CONFLICT_NOT_RESOLVED (the value was applied but the "
        "conflict remains; do not apply it again). If error_code is CONFLICT_API_UNAVAILABLE, "
        "do NOT retry." + _PRESENTATION_RULES
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application")
async def solve_conflict(
    name: Annotated[
        str | None,
        Field(
            description=(
                "Part of the conflict name as shown in the Conflicts Viewer, e.g. "
                "'Invalid cycle time'."
            ),
        ),
    ] = None,
    context_path: Annotated[
        str | None,
        Field(description="Part of the conflict's context path, e.g. 'CAN1/Frame1'."),
    ] = None,
    property: Annotated[
        str | None,
        Field(description="Part of the affected property or relation name, e.g. 'Cycle time'."),
    ] = None,
    conflict_id: Annotated[
        str | None,
        Field(
            description=(
                "Internal conflict_id from get_conflicts_snapshot or get_conflict_details. Use it "
                "instead of name/context_path/property when it is already known."
            ),
        ),
    ] = None,
    value: Annotated[
        StrictPropertyValue | None,
        Field(
            description=(
                "Value to apply, e.g. 0.01, false, or 'CAN 1'. For a property or relation that "
                "holds objects, the name or path of the object to assign, e.g. 'Periodic Task 1' "
                "or 'SCALEXIO Rack/Rtpc'. Omit to apply the best suggested value. "
                "Pass a value rated Avoid only when the user explicitly accepts it."
            ),
        ),
    ] = None,
) -> str:
    return await svc.solve_conflict(conflict_id, name, context_path, property, value)


@mcp.tool(
    name="solve_all_conflicts",
    description=(
        "Solve all conflicts that have an applicable suggested value through the "
        "ConfigurationDesk Conflicts API (ConfigurationDesk 2026-B or later), including "
        "conflicts created by earlier changes in the same run. Each conflict is attempted at "
        "most once; the best suggestion (Preferred before Acceptable) is applied, never one "
        "rated Avoid, without a value, or unreadable, and never one that restores a value this "
        "run already replaced (that would bring an earlier conflict back). After every change a "
        "new snapshot verifies the result. Stops when no applicable suggestion is left or after "
        "max_changes changes. Returns solved (previous and applied value per conflict), "
        "created_during_run, and unsolved with reason_code: NO_SUGGESTED_VALUE (follow "
        "next_action: description first, then the documented remedy, then solve_conflict with an "
        "explicit value or the owning domain tool, or tell the user), WOULD_UNDO_CHANGE "
        "(trade-off; explain it to the user), APPLY_FAILED, NOT_ATTEMPTED (still solvable: "
        "max_changes was reached, or it was solved once and came back). Some conflicts may stay "
        "unsolved; "
        "that is an expected result, not an error. If error_code is CONFLICT_API_UNAVAILABLE, "
        "do NOT retry: call check_conflicts instead." + _PRESENTATION_RULES
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application")
async def solve_all_conflicts(
    max_changes: Annotated[
        int,
        Field(
            ge=1,
            le=svc.MAX_MAX_CHANGES,
            description=(
                f"Maximum number of values to apply in this run. Defaults to "
                f"{svc.DEFAULT_MAX_CHANGES}; maximum {svc.MAX_MAX_CHANGES}."
            ),
        ),
    ] = svc.DEFAULT_MAX_CHANGES,
) -> str:
    return await svc.solve_all_conflicts(max_changes)
