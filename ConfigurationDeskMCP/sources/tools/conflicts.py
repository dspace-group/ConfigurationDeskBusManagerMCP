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
