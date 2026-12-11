# Conflict Tools

**Domain:** Configuration conflicts read through the ConfigurationDesk Conflicts API

Use this domain to inspect the conflicts of the active application through the
Conflicts API (`ActiveApplication.ConflictManager`), which ConfigurationDesk
provides from 2026-B (26.4). For older releases, use `check_conflicts` in
[Working Views and Conflicts](working-view-mcp-tools.md); it reads conflicts
through the XML export and remains supported.

## Tool Contract

| Tool | Purpose | Safety notes |
|---|---|---|
| `get_conflicts_snapshot` | Take a conflicts snapshot: creation time, total count, counts per severity, and a page of conflict summaries. | Read-only; paginated with `offset` and `limit`. |
| `get_conflict_details` | Read the details of conflicts selected by name, context path, or property. | Read-only; returns at most `limit` matches (default 20, maximum 100). |
| `solve_conflict` | Apply a suggested or given value to one conflict and verify the result. | Changes project state; never applies a suggestion rated `Avoid` automatically. |
| `solve_all_conflicts` | Solve every conflict that has an applicable suggestion, including conflicts created along the way. | Changes project state; bounded by `max_changes` (default 50). |

## Snapshot Response

| Field | Meaning |
|---|---|
| `snapshot_time_utc` | ISO 8601 UTC time when ConfigurationDesk created the snapshot. |
| `count` | Total number of conflicting settings in the snapshot. |
| `severity_counts` | Number of conflicts per severity (`Error`, `Warning`, `Info`). |
| `context_set_counts` | Number of conflicts per context set, for example `{"ApplicationAndTaskModeling": 4}`. |
| `conflicts` | The requested page of conflicts. |

When reporting conflicts to users, group them by `context_set` (as the
Conflicts Viewer does) and identify each conflict by `name`, `context_path`,
and `property`. `conflict_id`, `index`, and `type` are internal references for
follow-up tool calls and do not appear in the ConfigurationDesk UI; the tool
descriptions instruct MCP hosts not to show them.

Each conflict is one conflicting setting reported by ConfigurationDesk and contains:

| Field | Meaning |
|---|---|
| `conflict_id` | Identifier derived from the conflict type, context set, context path, and affected property. It stays the same across snapshots while the conflict exists. Identical conflicts in one snapshot get the suffixes `-2`, `-3`, ... in order of occurrence; these suffixes shift when an earlier identical conflict is solved. |
| `index` | Position in this snapshot only. Do not reuse it after the configuration changes. |
| `name` | Display name of the conflict type, as shown in the Conflicts Viewer. |
| `type` | Internal conflict type name. |
| `context_set` | Context set, for example `ApplicationAndTaskModeling`. |
| `context_path` | Slash-delimited path of the conflicting setting under the context set. |
| `property` | Affected property or relation; empty when the conflict has none. |
| `severity` | `Error`, `Warning`, or `Info`. |
| `effects` | Effects such as `AbortBuild` or `ConfigurationWarning`. |
| `suggested_value_count` | Number of values ConfigurationDesk suggests for resolving the conflict. |

## Conflict Details

`get_conflict_details` selects conflicts by what users see in the Conflicts
Viewer instead of by `conflict_id`:

| Parameter | Matching |
|---|---|
| `name` | Part of the conflict name, for example `No processing unit application defined`. |
| `context_path` | Part of the context path, for example `CAN1/Frame1`. |
| `property` | Part of the affected property or relation, for example `Cycle time`. |

Matching ignores case and extra whitespace. At least one parameter is
required; when several are given, a conflict must match all of them. Each
match returns the snapshot fields above plus:

| Field | Meaning |
|---|---|
| `affected_object` | `name`, `role` (most specific role, for example `Task` or `ProcessingUnitApplication`), `type`, and `path` of the affected object, or `null` when the conflict has none. |
| `current_value` | Current value of the affected property or relation. A single object is described like `affected_object`; a relation is a list of such objects (empty when nothing is assigned). |
| `value_type` | Type name of the current value; empty when unavailable. |
| `additional_details` | Extra explanation lines from ConfigurationDesk. |
| `suggested_values` | Values that resolve the conflict, each with `value`, `value_type`, and `rating` (`Preferred`, `Acceptable`, or `Avoid`). When ConfigurationDesk cannot deliver a suggested value through COM, `value` is `null` and `read_error` holds the reason; the other suggestions are still returned. |
| `description` | Description of the conflict type. When ConfigurationDesk cannot describe the type, it is empty and `description_error` holds the reason. |

The response also contains `match_count` (all matches), `returned_count`, and
`truncated` (`true` when more conflicts matched than `limit`). If nothing
matches, the tool returns `CONFLICT_NOT_FOUND`; call `get_conflicts_snapshot`
to see the current conflicts.

## Solving a Conflict

`solve_conflict` changes exactly one conflict. Select it with the same
`name`, `context_path`, and `property` parameters as `get_conflict_details`
(the selection must match exactly one conflict, otherwise the tool returns
`AMBIGUOUS_CONFLICT` with the candidates), or with a known `conflict_id`.

1. The tool takes a snapshot and locates the conflict.
2. It chooses the value to apply:
   - With `value`, that value is applied. When it equals a suggested value,
     the suggestion itself is applied, so object references work too. For a
     property or relation that holds objects (for example `Assigned to` or
     `Assigned processing unit`), pass the name or path of the object to
     assign; it is looked up in the application configuration, hardware, and
     build configuration trees and applied only when exactly one object matches.
   - Without `value`, the best suggested value is applied: `Preferred` before
     `Acceptable`. Suggestions rated `Avoid`, suggestions without a value, and
     suggestions that could not be read are never applied automatically.
3. It applies the value through the conflicting setting's `Apply` method.
4. It takes another snapshot and compares it with the first one.

| Result | Meaning |
|---|---|
| `success=true`, `verified=true` | The conflict is gone. The response contains `previous_value`, `applied_value`, `new_conflicts` (conflicts the change caused), `other_resolved_count`, and `remaining_count`. Each new conflict has `solvable_by_suggestion` and `would_undo_this_change`; `next_action` tells the host to solve the new conflicts next, except those whose suggestion would restore the replaced value and bring the solved conflict back. |
| `NO_SUGGESTED_VALUE` | Nothing was changed: the conflict has no suggested value, or none that can be applied automatically (rated `Avoid`, without a value, or unreadable); the error message counts each reason. `details` holds the conflict details, including `description`. `next_action` tells the host to read the description first and, when it is empty, look up the conflict's remedy in the "ConfigurationDesk Conflicts" documentation when a documentation tool is available, carry it out with `solve_conflict` and an explicit value or with the owning domain tool, and otherwise tell the user the remedy. |
| `OBJECT_NOT_FOUND` | No object with the given name or path exists. Create it with the owning domain tool first, or check the name. |
| `AMBIGUOUS_OBJECT` | Several objects match the given name; `object_candidates` lists their paths. Call again with the intended path. |
| `APPLY_FAILED` | ConfigurationDesk rejected the value; the error message explains why. |
| `CONFLICT_NOT_RESOLVED` | The value was applied, but the conflict is still reported. Do not apply the same value again; use `undo` to revert it if needed. |
| `CONFLICT_NOT_FOUND` | The conflict is not in the current snapshot; it may already be resolved. |
| `verified=false` | The value was applied, but the follow-up snapshot failed. Call `get_conflicts_snapshot` to check. |

## Solving All Conflicts

`solve_all_conflicts` repeats the `solve_conflict` steps until no conflict with
an applicable suggestion is left:

1. Take a snapshot and pick the first conflict not attempted yet whose best
   suggestion can be applied (same rules as `solve_conflict`).
2. Apply it and take a new snapshot. Conflicts created by the change are
   candidates in the next round.
3. Stop when nothing applicable is left or after `max_changes` changes.

Two rules prevent endless loops: each conflict is attempted at most once, and a
suggestion is skipped when it would restore a value this run already replaced
(for example, a warning that suggests turning off a setting the run turned on to
solve an error). Identical conflicts (same type, context set, context path, and
property) are tracked together: solving one of them does not stop the others
from being attempted.

The response contains `solved` (with previous and applied values),
`created_during_run`, `changes_applied`, `max_changes_reached`, and `unsolved`.
Each unsolved conflict has a `reason_code`:

| `reason_code` | Meaning |
|---|---|
| `NO_SUGGESTED_VALUE` | No applicable suggestion. Read the description, then the documented remedy, and solve it with `solve_conflict` and an explicit value or the owning domain tool, or tell the user. |
| `WOULD_UNDO_CHANGE` | Its suggestion would bring back a conflict solved in this run; explain the trade-off to the user. |
| `APPLY_FAILED` | ConfigurationDesk rejected the value, or the conflict remained after applying it. |
| `NOT_ATTEMPTED` | It still has an applicable suggestion, but `max_changes` was reached, or it was solved once in this run and came back. Call `solve_all_conflicts` again, or confirm with the user before using `solve_conflict`. |

Unsolved conflicts are an expected result, not an error.

## Conflict Workflow

1. Call `get_conflicts_snapshot` after configuration changes.
2. If `next_offset` is not `null`, call it again with that `offset`.
3. Call `get_conflict_details` with the conflict's name, context path, or
   property to see what to change.
4. Call `solve_conflict` when the conflict has a suggested value. Otherwise,
   use the owning domain tool to resolve the issue, then take a new snapshot.
5. If the response has `error_code` `CONFLICT_API_UNAVAILABLE`, the installed
   ConfigurationDesk release has no Conflicts API. Do not retry; call
   `check_conflicts` instead.

## Related Guides

- [Working Views and Conflicts](working-view-mcp-tools.md)
- [Build Management](build-management-mcp-tools.md)
- [Compatibility Matrix](../compatibility.md)
