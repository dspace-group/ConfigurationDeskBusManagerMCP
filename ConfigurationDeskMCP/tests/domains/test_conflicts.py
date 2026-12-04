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

COVERS = ("get_conflicts_snapshot", "get_conflict_details")


class _ComCollection:
    def __init__(self, items):
        self._items = list(items)
        self.Count = len(self._items)

    def Item(self, index):
        return self._items[index]


class _ComObject(SimpleNamespace):
    """Stand-in for a late-bound COM data object; ``_oleobj_`` marks it as COM."""

    _oleobj_ = object()


def _com_setting(
    display_name,
    *,
    severity=2,
    effects=(2, 3),
    context_path="Executable application: No processing unit application defined",
    property_name="",
    suggested_values=(),
    affected_object=None,
    value=None,
    value_type="",
    additional_details=(),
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
        AffectedObject=affected_object,
        Value=value,
        ValueType=value_type,
        AdditionalDetails=_ComCollection(additional_details),
    )


def _suggestion(value, rating, value_type="Double"):
    return SimpleNamespace(Value=value, ValueType=value_type, Rating=rating)


def _connection(manager):
    return SimpleNamespace(active=SimpleNamespace(ConflictManager=manager))


def _com_manager(settings, descriptions=None):
    descriptions = descriptions or {}
    snapshot = SimpleNamespace(
        CreationTimeUtc=datetime(2026, 12, 3, 8, 57, 36, tzinfo=timezone.utc),
        ConflictingSettings=_ComCollection(settings),
    )

    def describe(conflict_type):
        if conflict_type not in descriptions:
            raise RuntimeError(f"Unknown conflict type '{conflict_type}'.")
        return descriptions[conflict_type]

    return SimpleNamespace(GetConflictsSnapshot=lambda: snapshot, GetConflictDescription=describe)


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


def _use_com(monkeypatch, manager):
    """Route the service's dispatch through the real bridge function on fake COM objects."""

    async def com_dispatch(fn, _connection_arg, *args, **_kwargs):
        return fn(_connection(manager), *args)

    monkeypatch.setattr(conflicts_service, "dispatch", com_dispatch)


def test_read_conflicts_snapshot_maps_com_values():
    snapshot_settings = [
        _com_setting("Executable application: No processing unit application defined"),
        _com_setting(
            "Unused frame",
            severity=1,
            effects=(1, 4),
            context_path="CAN1/Frame1",
            property_name="Cycle time",
            suggested_values=(_suggestion(10, 1), _suggestion(20, 2)),
        ),
    ]
    manager = _com_manager(snapshot_settings)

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


def _cycle_time_conflict():
    bus_config = _ComObject(Name="CAN1", Type=SimpleNamespace(Name="BusConfiguration"), Parent=None)
    frame = _ComObject(Name="Frame1", Type=SimpleNamespace(Name="BusFrame"), Parent=bus_config)
    return _com_setting(
        "Frame: Invalid cycle time",
        severity=1,
        effects=(1,),
        context_path="CAN1/Frame1",
        property_name="Cycle time",
        affected_object=frame,
        value=0.0,
        value_type="Double",
        additional_details=("Cycle time must be greater than 0.",),
        suggested_values=(_suggestion(0.01, 1), _suggestion(1.0, 3)),
    )


def test_get_conflict_details_selects_by_visible_fields(fake_bridge, monkeypatch):
    manager = _com_manager(
        [
            _com_setting("Executable application: No processing unit application defined"),
            _cycle_time_conflict(),
        ],
        descriptions={"Type.Frame: Invalid cycle time": "The cycle time is invalid."},
    )
    _use_com(monkeypatch, manager)

    payload = run_ok(
        conflicts_service.get_conflict_details(name="invalid  CYCLE", context_path="frame1")
    )

    assert payload["match_count"] == 1
    assert payload["truncated"] is False
    [conflict] = payload["conflicts"]
    assert conflict["name"] == "Frame: Invalid cycle time"
    assert conflict["property"] == "Cycle time"
    assert conflict["affected_object"] == {
        "name": "Frame1",
        "type": "BusFrame",
        "path": "CAN1/Frame1",
    }
    assert conflict["current_value"] == 0.0
    assert conflict["value_type"] == "Double"
    assert conflict["additional_details"] == ["Cycle time must be greater than 0."]
    assert conflict["suggested_values"] == [
        {"value": 0.01, "value_type": "Double", "rating": "Preferred"},
        {"value": 1.0, "value_type": "Double", "rating": "Avoid"},
    ]
    assert conflict["description"] == "The cycle time is invalid."
    assert conflict["conflict_id"].startswith("c-")


def test_get_conflict_details_reports_unavailable_description_and_missing_object(
    fake_bridge, monkeypatch
):
    _use_com(
        monkeypatch,
        _com_manager(
            [_com_setting("Executable application: No processing unit application defined")]
        ),
    )

    payload = run_ok(conflicts_service.get_conflict_details(name="processing unit"))

    [conflict] = payload["conflicts"]
    assert conflict["affected_object"] is None
    assert conflict["suggested_values"] == []
    assert conflict["description"] == ""
    assert "Unknown conflict type" in conflict["description_error"]


def test_get_conflict_details_limits_detail_reads(fake_bridge, monkeypatch):
    _use_com(monkeypatch, _com_manager([_cycle_time_conflict() for _ in range(3)]))

    payload = run_ok(conflicts_service.get_conflict_details(property_name="cycle", limit=2))

    assert payload["match_count"] == 3
    assert payload["returned_count"] == 2
    assert payload["truncated"] is True
    assert len({c["conflict_id"] for c in payload["conflicts"]}) == 2


def test_get_conflict_details_reports_no_match(fake_bridge, monkeypatch):
    _use_com(monkeypatch, _com_manager([_cycle_time_conflict()]))

    payload = run_raw(conflicts_service.get_conflict_details(name="missing bus access"))

    assert payload["success"] is False
    assert payload["error_code"] == "CONFLICT_NOT_FOUND"
    assert "get_conflicts_snapshot" in payload["next_action"]


def test_get_conflict_details_requires_a_selector(fake_bridge):
    payload = run_raw(conflicts_service.get_conflict_details(name="  "))

    assert payload["success"] is False
    assert payload["error_code"] == "INVALID_INPUT"
