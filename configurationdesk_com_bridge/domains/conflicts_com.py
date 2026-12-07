"""COM wrappers for the ConfigurationDesk Conflicts API (``ActiveApplication.ConflictManager``).

The Conflicts API is available from ConfigurationDesk 2026-B (26.4). Older releases
only provide the XML export used by ``working_view_com.check_conflicts``.

Member names follow the type library exposed by the running ConfigurationDesk
26.4 COM server (``ICaConflictsSnapshot.ConflictingSettings`` of
``ICaConflictingSetting`` entries). They differ from the interface definitions in
``AutomationAssemblies\\ConfigurationDeskAutomationInterfaceDefinitions.26.4.dll``,
so verify changes against the live type library, not that assembly.

All functions must be called on the STA thread via dispatch().
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Iterator

from configurationdesk_com_bridge.errors import BridgeOperationError

CONFLICT_API_UNAVAILABLE = "CONFLICT_API_UNAVAILABLE"

# Numeric values of the dSPACE.ToolAutomation.CfgDesk.Conflicts enums, which
# arrive as plain integers through late-bound COM.
SEVERITY_NAMES: dict[int, str] = {0: "Info", 1: "Warning", 2: "Error"}
EFFECT_NAMES: dict[int, str] = {
    0: "Undefined",
    1: "ConfigurationWarning",
    2: "AbortBuild",
    3: "AbortBscFileGeneration",
    4: "WarningDuringBuild",
    5: "WarningDuringBscFileGeneration",
    6: "GenerateNoCode",
    7: "GenerateDefaultCode",
    8: "GenerateNoCodeBscFileGeneration",
    9: "GenerateDefaultCodeBscFileGeneration",
    10: "AbortSave",
    11: "AbortImportExportExternalCableHarness",
    12: "AbortImportExportHardwareTopology",
    13: "AbortImportExportModelTopology",
    14: "AbortImportExportWorkingView",
    15: "PreventHardwareAssemblyExport",
}

# DISP_E_MEMBERNOTFOUND and DISP_E_UNKNOWNNAME: the member does not exist in this release.
_MISSING_MEMBER_HRESULTS = frozenset({0x80020003, 0x80020006})


RATING_NAMES: dict[int, str] = {1: "Preferred", 2: "Acceptable", 3: "Avoid"}

_MAX_PARENT_DEPTH = 32


def read_conflicts_snapshot(
    connection,
    select: Callable[[dict[str, Any]], bool] | None = None,
    max_details: int = 0,
) -> dict[str, Any]:
    """Take a conflicts snapshot and return its creation time and conflicting-setting summaries.

    When *select* is given, the first *max_details* summaries it accepts also get
    a ``details`` entry, read from the same snapshot so details and summaries
    cannot diverge.
    """
    manager = _conflict_manager(connection)
    snapshot = manager.GetConflictsSnapshot()
    descriptions: dict[str, dict[str, Any]] = {}
    conflicts = []
    for index, setting in enumerate(_items(snapshot.ConflictingSettings)):
        summary = _read_conflict_summary(setting, index)
        if select is not None and max_details > 0 and select(summary):
            max_details -= 1
            summary["details"] = _read_conflict_details(setting)
            if summary["type"] not in descriptions:
                descriptions[summary["type"]] = _read_description(manager, summary["type"])
            summary["details"].update(descriptions[summary["type"]])
        conflicts.append(summary)
    return {"creation_time_utc": _utc_iso(snapshot.CreationTimeUtc), "conflicts": conflicts}


IDENTITY_FIELDS = ("type", "context_set", "context_path", "property")


def apply_conflict_value(
    connection,
    identity: dict[str, Any],
    occurrence: int,
    choose: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """Apply a value to the *occurrence*-th conflicting setting matching *identity*.

    The setting is located in a fresh snapshot by its identity fields rather than
    by index, because indexes shift between snapshots. *choose* receives the
    setting's details and returns ``{"suggestion_index": i}``, ``{"value": v}``,
    or ``{"reason": ...}`` to skip applying.
    """
    snapshot = _conflict_manager(connection).GetConflictsSnapshot()
    seen = 0
    for setting in _items(snapshot.ConflictingSettings):
        summary = _read_conflict_summary(setting, 0)
        if any(summary[field] != identity[field] for field in IDENTITY_FIELDS):
            continue
        seen += 1
        if seen != occurrence:
            continue

        details = _read_conflict_details(setting)
        choice = choose(details)
        if "suggestion_index" in choice:
            suggestion = setting.SuggestedValues.Item(choice["suggestion_index"])
            raw_value = suggestion.Value
            applied = details["suggested_values"][choice["suggestion_index"]]
        elif "value" in choice:
            raw_value = choice["value"]
            applied = {"value": raw_value, "value_type": "", "rating": ""}
        else:
            return {"found": True, "applied": False, "reason": choice.get("reason", ""), **details}

        try:
            setting.Apply(raw_value)
        except Exception as exc:  # noqa: BLE001
            return {
                "found": True,
                "applied": False,
                "apply_error": _com_message(exc),
                "attempted_value": applied,
                **details,
            }
        return {"found": True, "applied": True, "applied_value": applied, **details}
    return {"found": False, "applied": False}


def _conflict_manager(connection) -> Any:
    try:
        return connection.active.ConflictManager
    except AttributeError as exc:
        raise _api_unavailable(exc) from exc
    except Exception as exc:
        hresult = getattr(exc, "hresult", None)
        if hresult is not None and hresult & 0xFFFFFFFF in _MISSING_MEMBER_HRESULTS:
            raise _api_unavailable(exc) from exc
        raise


def _api_unavailable(exc: Exception) -> BridgeOperationError:
    return BridgeOperationError(
        f"The ConfigurationDesk Conflicts API (ConflictManager) is not available: {exc}",
        error_code=CONFLICT_API_UNAVAILABLE,
        recovery_hint=(
            "This ConfigurationDesk release does not provide the Conflicts API "
            "(introduced with 2026-B). Use `check_conflicts` instead."
        ),
    )


def _read_conflict_summary(setting: Any, index: int) -> dict[str, Any]:
    return {
        "index": index,
        "type": setting.ConflictType,
        "name": setting.ConflictTypeDisplayName,
        "context_set": setting.ContextSet,
        "context_path": setting.ContextPath,
        "property": setting.Name,
        "severity": _enum_name(setting.Severity, SEVERITY_NAMES),
        "effects": [_enum_name(effect, EFFECT_NAMES) for effect in _items(setting.Effects)],
        "suggested_value_count": int(setting.SuggestedValues.Count),
    }


def _read_conflict_details(setting: Any) -> dict[str, Any]:
    details: dict[str, Any] = {"affected_object": _describe_object(setting.AffectedObject)}
    try:
        details["current_value"] = _json_value(setting.Value)
    except Exception as exc:  # noqa: BLE001
        details["current_value"] = None
        details["current_value_error"] = _com_message(exc)
    suggestions = setting.SuggestedValues
    details.update(
        {
            "value_type": setting.ValueType or "",
            "additional_details": [str(item) for item in _items(setting.AdditionalDetails)],
            "suggested_values": [
                _read_suggestion(suggestions, index) for index in range(int(suggestions.Count))
            ],
        }
    )
    return details


def _read_suggestion(suggestions: Any, index: int) -> dict[str, Any]:
    """Read one suggested value; a failure is reported in ``read_error`` instead of raised.

    Some suggested objects cannot be marshalled through COM (ConfigurationDesk reports
    "ComVisible(false) parent ... QueryInterface calls for IDispatch ... are disallowed").
    """
    entry: dict[str, Any] = {"value": None, "value_type": "", "rating": ""}
    try:
        suggestion = suggestions.Item(index)
    except Exception as exc:  # noqa: BLE001
        return {**entry, "read_error": _com_message(exc)}
    entry["value_type"] = _safe(lambda: suggestion.ValueType) or ""
    rating = _safe(lambda: suggestion.Rating)
    entry["rating"] = "" if rating is None else _enum_name(rating, RATING_NAMES)
    try:
        entry["value"] = _json_value(suggestion.Value)
    except Exception as exc:  # noqa: BLE001
        entry["read_error"] = _com_message(exc)
    return entry


def _read_description(manager: Any, conflict_type: str) -> dict[str, Any]:
    # ConfigurationDesk rejects some conflict types it reports itself ("Unknown conflict type").
    try:
        return {"description": manager.GetConflictDescription(conflict_type) or ""}
    except Exception as exc:  # noqa: BLE001
        return {"description": "", "description_error": _com_message(exc)}


def _describe_object(obj: Any) -> dict[str, Any] | None:
    if obj is None:
        return None
    return {
        "name": _safe(lambda: obj.Name) or "",
        "role": _object_role(obj),
        "type": _object_type(obj),
        "path": _object_path(obj),
    }


def _object_role(obj: Any) -> str:
    # The first role is the most specific one, e.g. ['Task', 'TaskBase', 'XPathNode'].
    roles = _safe(lambda: obj.Roles)
    first = _safe(lambda: next(_items(roles), None)) if roles is not None else None
    return str(first or "")


def _object_type(obj: Any) -> str:
    data_type = _safe(lambda: obj.Type)
    name = _safe(lambda: data_type.Name) if data_type is not None else None
    return str(name or _safe(lambda: obj.ImplementingType) or "")


def _object_path(obj: Any) -> str:
    parts: list[str] = []
    node = obj
    for _ in range(_MAX_PARENT_DEPTH):
        name = _safe(lambda: node.Name)
        if not name:
            break
        parts.append(str(name))
        node = _safe(lambda: node.Parent)
        if node is None:
            break
    return "/".join(reversed(parts))


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, datetime):
        return _utc_iso(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if hasattr(value, "_oleobj_"):
        # Relations arrive as ICaDataObjects collections (Count/Item); ICaDataObject has no Count.
        if _safe(lambda: value.Count) is not None:
            return [_json_value(item) for item in _items(value)]
        return _describe_object(value)
    return str(value)


def _safe(read: Callable[[], Any]) -> Any:
    try:
        return read()
    except Exception:  # noqa: BLE001
        return None


def _com_message(exc: Exception) -> str:
    excepinfo = getattr(exc, "excepinfo", None)
    if excepinfo and len(excepinfo) > 2 and excepinfo[2]:
        return str(excepinfo[2])
    return str(exc)


def _items(collection: Any) -> Iterator[Any]:
    if collection is None:
        return
    for index in range(int(collection.Count)):
        yield collection.Item(index)


def _enum_name(value: Any, names: dict[int, str]) -> str:
    if isinstance(value, str):
        return value
    try:
        return names.get(int(value), str(value))
    except (TypeError, ValueError):
        return str(value)


def _utc_iso(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    return str(value)
