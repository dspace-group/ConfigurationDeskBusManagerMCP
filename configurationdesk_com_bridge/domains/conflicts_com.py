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
from typing import Any, Iterator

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


def read_conflicts_snapshot(connection) -> dict[str, Any]:
    """Take a conflicts snapshot and return its creation time and conflicting-setting summaries."""
    snapshot = _conflict_manager(connection).GetConflictsSnapshot()
    return {
        "creation_time_utc": _utc_iso(snapshot.CreationTimeUtc),
        "conflicts": [
            _read_conflict_summary(setting, index)
            for index, setting in enumerate(_items(snapshot.ConflictingSettings))
        ],
    }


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
