# -*- coding: utf-8 -*-
"""Conflict tools based on the ConfigurationDesk Conflicts API (ConflictManager)."""

from typing import Annotated

from pydantic import Field

from sources.server.app import mcp
from sources.server.preconditions import with_preconditions
from sources.services._pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT
from sources.services import conflicts_service as svc


@mcp.tool(
    name="get_conflicts_snapshot",
    description=(
        "Take a snapshot of all conflicts in the active application through the ConfigurationDesk "
        "Conflicts API (ConflictManager, ConfigurationDesk 2026-B or later). Returns "
        "snapshot_time_utc, count (total number of conflicting settings), severity_counts, and a "
        "page of conflicts. Each conflict has conflict_id, name, type, context_set, context_path "
        "(slash-delimited path under the context set), property (affected property or relation; "
        "empty if none), severity (Error, Warning, Info), effects (e.g. AbortBuild), and "
        "suggested_value_count. conflict_id stays the same across snapshots while the conflict "
        "exists; snapshot indexes do not. Results are paginated; call again with next_offset to "
        "retrieve later pages. If error_code is CONFLICT_API_UNAVAILABLE, do NOT retry: call "
        "check_conflicts instead."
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
        "summary plus affected_object (name, type, path), current_value, value_type, "
        "additional_details, suggested_values (value, value_type, rating Preferred/Acceptable/"
        "Avoid), and description. match_count is the total number of matches; truncated=true "
        "means more matched than limit. If error_code is CONFLICT_NOT_FOUND, call "
        "get_conflicts_snapshot to see the current conflicts. If error_code is "
        "CONFLICT_API_UNAVAILABLE, do NOT retry: call check_conflicts instead."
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
