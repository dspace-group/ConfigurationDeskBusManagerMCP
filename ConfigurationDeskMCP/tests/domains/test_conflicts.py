# -*- coding: utf-8 -*-
"""Domain: Conflicts API tools (sources/tools/conflicts.py)."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from configurationdesk_com_bridge.domains import conflicts_com
from configurationdesk_com_bridge.errors import BridgeOperationError
from sources.services import conflicts_service

from tests.domains.conftest import run_ok, run_raw

COVERS = ("get_conflicts_snapshot",)


class _ComCollection:
    def __init__(self, items):
        self._items = list(items)
        self.Count = len(self._items)

    def Item(self, index):
        return self._items[index]


def _com_setting(
    display_name,
    *,
    severity=2,
    effects=(2, 3),
    context_path="Executable application: No processing unit application defined",
    property_name="",
    suggested_values=(),
):
    # Member names mirror the live ConfigurationDesk 26.4 ICaConflictingSetting type library.
    return SimpleNamespace(
        ConflictType=f"Type.{display_name}",
        ConflictTypeDisplayName=display_name,
        ContextSet="ApplicationAndTaskModeling",
        ContextPath=context_path,
        Name=property_name,
        Severity=severity,
        Effects=_ComCollection(effects),
        SuggestedValues=_ComCollection(suggested_values),
    )


def _connection(manager):
    return SimpleNamespace(active=SimpleNamespace(ConflictManager=manager))


def _conflict(type_, context_path, *, severity="Error", index=0, property_name=""):
    return {
        "index": index,
        "type": type_,
        "name": type_,
        "context_set": "Bus Configurations",
        "context_path": context_path,
        "property": property_name,
        "severity": severity,
        "effects": [],
        "suggested_value_count": 0,
    }


class _FakeTypeLib:
    """Minimal ITypeLib stand-in exposing enums as (name, {value: member})."""

    def __init__(self, enums):
        self._enums = list(enums.items())

    def GetTypeInfoCount(self):
        return len(self._enums)

    def GetDocumentation(self, index):
        return (self._enums[index][0], None, 0, None)

    def GetTypeInfo(self, index):
        members = list(self._enums[index][1].items())
        return SimpleNamespace(
            GetTypeAttr=lambda: SimpleNamespace(cVars=len(members)),
            GetVarDesc=lambda i: SimpleNamespace(memid=i, value=members[i][0]),
            GetDocumentation=lambda memid: (members[memid][1], None, 0, None),
        )


def _com_manager(snapshot):
    library = _FakeTypeLib(
        {
            "Severity": {0: "Severity_Info", 1: "Severity_Warning", 2: "Severity_Error"},
            "ConflictEffect": {
                1: "ConflictEffect_ConfigurationWarning",
                2: "ConflictEffect_AbortBuild",
                3: "ConflictEffect_AbortBscFileGeneration",
                4: "ConflictEffect_WarningDuringBuild",
            },
            "Rating": {1: "Rating_Preferred"},
        }
    )
    type_info = SimpleNamespace(GetContainingTypeLib=lambda: (library, 0))
    return SimpleNamespace(
        GetConflictsSnapshot=lambda: snapshot,
        _oleobj_=SimpleNamespace(GetTypeInfo=lambda: type_info),
    )


def test_read_conflicts_snapshot_maps_com_values():
    snapshot = SimpleNamespace(
        CreationTimeUtc=datetime(2026, 12, 3, 8, 57, 36, tzinfo=timezone.utc),
        ConflictingSettings=_ComCollection(
            [
                _com_setting("Executable application: No processing unit application defined"),
                _com_setting(
                    "Unused frame",
                    severity=1,
                    effects=(1, 4),
                    context_path="CAN1/Frame1",
                    property_name="Cycle time",
                    suggested_values=("10", "20"),
                ),
            ]
        ),
    )
    manager = _com_manager(snapshot)

    result = conflicts_com.read_conflicts_snapshot(_connection(manager))

    assert result["creation_time_utc"] == "2026-12-03T08:57:36+00:00"
    assert result["conflicts"] == [
        {
            "index": 0,
            "type": "Type.Executable application: No processing unit application defined",
            "name": "Executable application: No processing unit application defined",
            "context_set": "ApplicationAndTaskModeling",
            "context_path": "Executable application: No processing unit application defined",
            "property": "",
            "severity": "Error",
            "effects": ["AbortBuild", "AbortBscFileGeneration"],
            "suggested_value_count": 0,
        },
        {
            "index": 1,
            "type": "Type.Unused frame",
            "name": "Unused frame",
            "context_set": "ApplicationAndTaskModeling",
            "context_path": "CAN1/Frame1",
            "property": "Cycle time",
            "severity": "Warning",
            "effects": ["ConfigurationWarning", "WarningDuringBuild"],
            "suggested_value_count": 2,
        },
    ]


def test_read_conflicts_snapshot_keeps_raw_values_without_type_library():
    setting = _com_setting("X", severity=2, effects=(16,))
    snapshot = SimpleNamespace(CreationTimeUtc="t", ConflictingSettings=_ComCollection([setting]))
    manager = SimpleNamespace(GetConflictsSnapshot=lambda: snapshot)

    result = conflicts_com.read_conflicts_snapshot(_connection(manager))

    assert result["conflicts"][0]["severity"] == "2"
    assert result["conflicts"][0]["effects"] == ["16"]


def test_read_conflicts_snapshot_reports_missing_conflict_api():
    class _LegacyApplication:
        def __getattr__(self, name):
            raise AttributeError(f"<unknown>.{name}")

    connection = SimpleNamespace(active=_LegacyApplication())

    with pytest.raises(BridgeOperationError) as excinfo:
        conflicts_com.read_conflicts_snapshot(connection)

    assert excinfo.value.error_code == conflicts_com.CONFLICT_API_UNAVAILABLE
    assert "check_conflicts" in excinfo.value.recovery_hint


def test_get_conflicts_snapshot(fake_bridge):
    payload = run_ok(conflicts_service.get_conflicts_snapshot())

    assert payload["snapshot_time_utc"] == "2026-12-03T07:50:00+00:00"
    assert payload["count"] == 0
    assert payload["conflicts"] == []
    assert payload["severity_counts"] == {"Error": 0, "Warning": 0, "Info": 0}


def test_get_conflicts_snapshot_pages_and_counts_by_severity(fake_bridge, monkeypatch):
    conflicts = [
        _conflict("A", "x", index=0),
        _conflict("B", "y", severity="Warning", index=1),
        _conflict("C", "z", index=2),
    ]

    async def fake_dispatch(*_args, **_kwargs):
        return {"creation_time_utc": "t", "conflicts": conflicts}

    monkeypatch.setattr(conflicts_service, "dispatch", fake_dispatch)

    payload = run_ok(conflicts_service.get_conflicts_snapshot(offset=1, limit=1))

    assert payload["count"] == 3
    assert payload["severity_counts"] == {"Error": 2, "Warning": 1, "Info": 0}
    assert [c["name"] for c in payload["conflicts"]] == ["B"]
    assert payload["next_offset"] == 2


def test_get_conflicts_snapshot_returns_display_labels(fake_bridge, monkeypatch):
    conflict = {
        **_conflict("A", "x"),
        "context_set": "ApplicationAndTaskModeling",
        "effects": ["AbortBuild", "AbortBscFileGeneration"],
    }

    async def fake_dispatch(*_args, **_kwargs):
        return {"creation_time_utc": "t", "conflicts": [conflict]}

    monkeypatch.setattr(conflicts_service, "dispatch", fake_dispatch)

    payload = run_ok(conflicts_service.get_conflicts_snapshot())

    assert payload["conflicts"][0]["context_set"] == "Application and Task Modeling"
    assert payload["conflicts"][0]["effects"] == ["Abort build", "Abort bsc file generation"]


def test_labels_are_derived_from_identifiers():
    assert conflicts_service.context_set_label("FutureSetOfBSCFiles") == "Future Set of BSC Files"
    assert conflicts_service.effect_label("AbortFutureExport") == "Abort future export"


def test_get_conflicts_snapshot_routes_old_releases_to_check_conflicts(fake_bridge, monkeypatch):
    async def legacy_dispatch(*_args, **_kwargs):
        raise BridgeOperationError(
            "not available", error_code=conflicts_com.CONFLICT_API_UNAVAILABLE
        )

    monkeypatch.setattr(conflicts_service, "dispatch", legacy_dispatch)

    payload = run_raw(conflicts_service.get_conflicts_snapshot())

    assert payload["success"] is False
    assert payload["error_code"] == "CONFLICT_API_UNAVAILABLE"
    assert payload["retryable"] is False
    assert "check_conflicts" in payload["next_action"]


def test_conflict_ids_survive_index_shifts_and_disambiguate_duplicates():
    before = conflicts_service.assign_conflict_ids(
        [_conflict("A", "x", index=0), _conflict("B", "y", index=1)]
    )
    after = conflicts_service.assign_conflict_ids([_conflict("B", "y", index=0)])
    same_path = conflicts_service.assign_conflict_ids(
        [
            _conflict("A", "x", index=0, property_name="P1"),
            _conflict("A", "x", index=1, property_name="P2"),
        ]
    )
    duplicates = conflicts_service.assign_conflict_ids(
        [_conflict("A", "x", index=0), _conflict("A", "x", index=1)]
    )

    assert after[0]["conflict_id"] == before[1]["conflict_id"]
    assert before[0]["conflict_id"] != before[1]["conflict_id"]
    assert same_path[0]["conflict_id"] != same_path[1]["conflict_id"]
    assert duplicates[1]["conflict_id"] == f"{duplicates[0]['conflict_id']}-2"
