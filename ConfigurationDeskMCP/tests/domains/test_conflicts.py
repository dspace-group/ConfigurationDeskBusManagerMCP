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

COVERS = ("get_conflicts_snapshot", "get_conflict_details", "solve_conflict")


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
    assert payload["context_set_counts"] == {"Bus Configurations": 3}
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
    frame = _ComObject(
        Name="Frame1",
        Roles=_ComCollection(["BusFrame", "XPathNode"]),
        Type=SimpleNamespace(Name="BusFrame"),
        Parent=bus_config,
    )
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
        "role": "BusFrame",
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


class _LiveManager:
    """Fake ConflictManager whose snapshots reflect values applied to its settings."""

    def __init__(self, settings):
        self.settings = list(settings)
        self.applied = []

    def GetConflictsSnapshot(self):
        return SimpleNamespace(
            CreationTimeUtc=datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc),
            ConflictingSettings=_ComCollection(list(self.settings)),
        )

    def GetConflictDescription(self, conflict_type):
        raise RuntimeError(f"Unknown conflict type '{conflict_type}'.")

    def make_applicable(self, setting, *, resolves=True, creates=(), error=None):
        def apply(value):
            if error:
                raise RuntimeError(error)
            self.applied.append(value)
            if resolves:
                self.settings.remove(setting)
            self.settings.extend(creates)

        setting.Apply = apply
        return setting


def test_solve_conflict_applies_best_rated_suggestion_and_reports_new_conflicts(
    fake_bridge, monkeypatch
):
    manager = _LiveManager([])
    caused = _com_setting(
        "Frame: Cycle time exceeds deadline", severity=1, context_path="CAN1/Frame1"
    )
    conflict = manager.make_applicable(
        _com_setting(
            "Frame: Invalid cycle time",
            context_path="CAN1/Frame1",
            property_name="Cycle time",
            value=0.0,
            suggested_values=(_suggestion(5.0, 3), _suggestion(1.0, 2), _suggestion(0.01, 1)),
        ),
        creates=(caused,),
    )
    manager.settings = [_com_setting("Unrelated"), conflict]
    _use_com(monkeypatch, manager)

    payload = run_ok(conflicts_service.solve_conflict(name="invalid cycle"))

    assert manager.applied == [0.01]
    assert payload["verified"] is True
    assert payload["previous_value"] == 0.0
    assert payload["applied_value"] == {
        "value": 0.01,
        "value_type": "Double",
        "rating": "Preferred",
    }
    assert payload["conflict"]["name"] == "Frame: Invalid cycle time"
    assert [c["name"] for c in payload["new_conflicts"]] == ["Frame: Cycle time exceeds deadline"]
    assert payload["remaining_count"] == 2
    assert payload["other_resolved_count"] == 0


def test_solve_conflict_never_applies_avoid_suggestions_automatically(fake_bridge, monkeypatch):
    manager = _LiveManager([])
    manager.settings = [
        manager.make_applicable(
            _com_setting("Bad", property_name="P", suggested_values=(_suggestion(1.0, 3),))
        )
    ]
    _use_com(monkeypatch, manager)

    payload = run_raw(conflicts_service.solve_conflict(name="bad"))

    assert manager.applied == []
    assert payload["error_code"] == "NO_SUGGESTED_VALUE"
    assert "Avoid" in payload["error"]
    assert payload["details"]["suggested_values"][0]["rating"] == "Avoid"


def test_solve_conflict_without_suggestion_returns_details_to_solve_it_otherwise(
    fake_bridge, monkeypatch
):
    manager = _LiveManager(
        [_com_setting("Executable application: No processing unit application defined")]
    )
    _use_com(monkeypatch, manager)

    payload = run_raw(conflicts_service.solve_conflict(name="processing unit"))

    assert payload["success"] is False
    assert payload["error_code"] == "NO_SUGGESTED_VALUE"
    assert payload["retryable"] is False
    assert "owning domain tool" in payload["next_action"]
    assert payload["details"]["affected_object"] is None
    assert "description_error" not in payload["details"]


def test_solve_conflict_applies_explicit_value(fake_bridge, monkeypatch):
    manager = _LiveManager([])
    suggested = manager.make_applicable(
        _com_setting(
            "A", context_path="x", property_name="P", suggested_values=(_suggestion(1.0, 3),)
        )
    )
    free = manager.make_applicable(_com_setting("B", context_path="y", property_name="Q"))
    manager.settings = [suggested, free]
    _use_com(monkeypatch, manager)

    run_ok(conflicts_service.solve_conflict(context_path="x", value=1.0))
    run_ok(conflicts_service.solve_conflict(context_path="y", value="CAN 1"))

    assert manager.applied == [1.0, "CAN 1"]


def test_solve_conflict_selects_by_conflict_id(fake_bridge, monkeypatch):
    manager = _LiveManager([])
    first = manager.make_applicable(_com_setting("A", context_path="x"))
    second = manager.make_applicable(_com_setting("A", context_path="x"))
    manager.settings = [first, second]
    _use_com(monkeypatch, manager)
    ids = [
        c["conflict_id"] for c in run_ok(conflicts_service.get_conflicts_snapshot())["conflicts"]
    ]

    payload = run_ok(conflicts_service.solve_conflict(conflict_id=ids[1], value=1))

    assert manager.settings == [first]
    assert payload["remaining_count"] == 1


def test_solve_conflict_reports_conflict_that_remains(fake_bridge, monkeypatch):
    manager = _LiveManager([])
    manager.settings = [
        manager.make_applicable(
            _com_setting("A", suggested_values=(_suggestion(1.0, 1),)), resolves=False
        )
    ]
    _use_com(monkeypatch, manager)

    payload = run_raw(conflicts_service.solve_conflict(name="A"))

    assert manager.applied == [1.0]
    assert payload["error_code"] == "CONFLICT_NOT_RESOLVED"
    assert "undo" in payload["next_action"]


def test_solve_conflict_reports_rejected_value(fake_bridge, monkeypatch):
    manager = _LiveManager([])
    manager.settings = [
        manager.make_applicable(
            _com_setting("A", suggested_values=(_suggestion(1.0, 1),)), error="Value out of range"
        )
    ]
    _use_com(monkeypatch, manager)

    payload = run_raw(conflicts_service.solve_conflict(name="A"))

    assert payload["error_code"] == "APPLY_FAILED"
    assert "Value out of range" in payload["error"]


def test_solve_conflict_requires_exactly_one_match(fake_bridge, monkeypatch):
    manager = _LiveManager(
        [_com_setting("Frame: Invalid cycle time", context_path=path) for path in ("A/1", "A/2")]
    )
    _use_com(monkeypatch, manager)

    payload = run_raw(conflicts_service.solve_conflict(name="invalid cycle"))

    assert payload["error_code"] == "AMBIGUOUS_CONFLICT"
    assert [c["context_path"] for c in payload["candidates"]] == ["A/1", "A/2"]


class _ComObjects(_ComCollection):
    """Stand-in for an ICaDataObjects relation collection."""

    _oleobj_ = object()


def test_get_conflict_details_lists_relation_values(fake_bridge, monkeypatch):
    tasks = [
        _ComObject(Name=name, Roles=_ComCollection(["Task", "XPathNode"]), Parent=None)
        for name in ("Task (1)", "Task (2)")
    ]
    setting = _com_setting(
        "Runnable function: Too many task assignments",
        context_path="Combi/Runnable Function 1",
        property_name="Assigned to",
        value=_ComObjects(tasks),
        value_type="ICaDataObjects",
    )
    empty = _com_setting(
        "Runnable function: No task assignment",
        context_path="Combi/Runnable Function 2",
        property_name="Assigned to",
        value=_ComObjects([]),
        value_type="ICaDataObjects",
    )
    _use_com(monkeypatch, _com_manager([setting, empty]))

    payload = run_ok(conflicts_service.get_conflict_details(property_name="assigned to"))

    many, none = payload["conflicts"]
    assert [v["name"] for v in many["current_value"]] == ["Task (1)", "Task (2)"]
    assert many["current_value"][0]["role"] == "Task"
    assert none["current_value"] == []


class _UnreadableSuggestion:
    """Suggested value whose Value cannot be marshalled through COM."""

    ValueType = "ICaDataObject"
    Rating = 1

    @property
    def Value(self):
        raise RuntimeError("Type 'ComponentFunction_227' has a ComVisible(false) parent")


def test_get_conflict_details_reports_unreadable_suggestion_per_value(fake_bridge, monkeypatch):
    setting = _com_setting(
        "Task: No runnable function assigned",
        property_name="Assigned runnable function",
        suggested_values=(_UnreadableSuggestion(), _suggestion(1.0, 2)),
    )
    _use_com(monkeypatch, _com_manager([setting]))

    payload = run_ok(conflicts_service.get_conflict_details(name="no runnable function"))

    unreadable, readable = payload["conflicts"][0]["suggested_values"]
    assert unreadable["value"] is None
    assert unreadable["rating"] == "Preferred"
    assert "ComVisible(false)" in unreadable["read_error"]
    assert readable == {"value": 1.0, "value_type": "Double", "rating": "Acceptable"}


def test_solve_conflict_skips_unreadable_suggestion(fake_bridge, monkeypatch):
    manager = _LiveManager([])
    manager.settings = [
        manager.make_applicable(
            _com_setting("A", suggested_values=(_UnreadableSuggestion(), _suggestion(1.0, 2)))
        )
    ]
    _use_com(monkeypatch, manager)

    payload = run_ok(conflicts_service.solve_conflict(name="A"))

    assert manager.applied == [1.0]
    assert payload["applied_value"]["rating"] == "Acceptable"


def test_solve_conflict_never_applies_suggestion_without_value(fake_bridge, monkeypatch):
    manager = _LiveManager([])
    manager.settings = [
        manager.make_applicable(
            _com_setting(
                "Processing unit application: No processing unit assigned",
                property_name="Assigned processing unit",
                value="",
                suggested_values=(_suggestion(None, 2, value_type=""),),
            )
        )
    ]
    _use_com(monkeypatch, manager)

    payload = run_raw(conflicts_service.solve_conflict(name="no processing unit"))

    assert manager.applied == []
    assert payload["error_code"] == "NO_SUGGESTED_VALUE"
    assert "1 have no value" in payload["error"]
