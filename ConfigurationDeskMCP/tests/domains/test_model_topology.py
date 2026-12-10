# -*- coding: utf-8 -*-
"""Domain: model topology tools (sources/tools/model_topology.py)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from configurationdesk_com_bridge.domains import model_topology_com
from sources.services import model_topology_service as model_svc

from tests.domains.conftest import run_ok, run_raw

COVERS = (
    "add_model",
    "replace_model",
    "remove_model",
    "analyze_models",
    "create_application_process",
    "optimize_application_process_configuration",
    "list_models",
    "add_model_to_signal_chain",
    "add_model_port_block_to_signal_chain",
    "list_model_port_blocks",
    "list_model_ports",
    "list_model_connections",
    "connect_model_port_to_model_port",
    "connect_model_port_block_to_model_port_block",
)


def _model_files(tmp_path, *names):
    paths = []
    for name in names:
        path = tmp_path / name
        path.write_bytes(b"")
        paths.append(str(path))
    return paths


def _record_dispatch(monkeypatch, *, pua_names=("PUA_1",), process_names=("AppProcess",)):
    """Route dispatch through the fake bridge and record ``(name, args)`` of every call."""
    from tests import _fake_bridge

    returns = _fake_bridge.dispatch_returns()
    returns["list_processing_unit_application_names"] = list(pua_names)
    returns["list_application_process_names"] = list(process_names)
    calls = []

    async def fake_dispatch(fn, *args, **kwargs):
        calls.append((fn.__name__, args[1:]))
        handler = returns[fn.__name__]
        return handler(*args[1:]) if callable(handler) else handler

    monkeypatch.setattr(model_svc, "dispatch", fake_dispatch)
    monkeypatch.setattr(model_svc, "get_connection", lambda: SimpleNamespace())
    return calls


def _call(calls, name):
    return [args for called, args in calls if called == name]


def test_add_model(fake_bridge, tmp_path):
    paths = _model_files(tmp_path, "CentralGatewayECU_64-bit.sic")
    payload = run_ok(model_svc.add_models(paths))
    assert "CentralGatewayECU_64-bit" in payload["added"]


def test_add_models_per_model_decides_analysis_by_file_type(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch)
    paths = _model_files(tmp_path, "Plant.slx", "Legacy.MDL", "Restbus.sic", "Bus.bsc", "Ecu.fmu")

    payload = run_ok(model_svc.add_models(paths, "per_model"))

    (args,) = _call(calls, "add_models")
    models, mode, shared_name = args
    assert [analyze for _, analyze in models] == [True, True, False, False, False]
    assert mode == model_topology_com.AP_ONE_FOR_EACH
    assert shared_name is None
    assert payload["verified"] is True
    assert payload["assignments"]["Plant"] == ["Plant"]
    assert payload["processing_unit_application"] == "PUA_1"


def test_add_models_none_creates_no_application_process(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch, pua_names=["PUA_1", "PUA_2"])
    paths = _model_files(tmp_path, "A.fmu", "B.fmu")

    payload = run_ok(model_svc.add_models(paths, "none"))

    (args,) = _call(calls, "add_models")
    assert args[1] == model_topology_com.AP_NONE
    assert not _call(calls, "list_processing_unit_application_names")
    assert payload["created_processes"] == []
    assert payload["added"] == ["A", "B"]


def test_add_models_new_shared_names_the_application_process(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch)
    paths = _model_files(tmp_path, "A.fmu", "B.slx")

    payload = run_ok(model_svc.add_models(paths, "new_shared", application_process="Shared_AP"))

    (args,) = _call(calls, "add_models")
    assert args[1:] == (model_topology_com.AP_ONE_FOR_ALL, "Shared_AP")
    assert payload["created_processes"] == ["Shared_AP"]
    assert payload["assignments"] == {"A": ["Shared_AP"], "B": ["Shared_AP"]}


def test_add_models_per_model_with_several_processing_unit_applications(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch, pua_names=["PUA_1", "PUA_2"])
    paths = _model_files(tmp_path, "A.fmu", "B.fmu")
    offered = []

    async def choose(names):
        offered.extend(names)
        return "pua_2"

    payload = run_ok(
        model_svc.add_models(paths, "per_model", choose_processing_unit_application=choose)
    )

    assert offered == ["PUA_1", "PUA_2"]
    assert _call(calls, "add_models")[0][1] == model_topology_com.AP_NONE
    assert _call(calls, "create_preconfigured_application_processes") == [(["A", "B"], "PUA_2")]
    assert payload["multiple_processing_unit_applications_workaround"] is True
    assert payload["created_processes"] == ["A", "B"]
    assert payload["processing_unit_application"] == "PUA_2"


def test_add_models_new_shared_with_several_processing_unit_applications(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch, pua_names=["PUA_1", "PUA_2"])
    paths = _model_files(tmp_path, "A.fmu", "B.fmu")

    payload = run_ok(
        model_svc.add_models(
            paths,
            "new_shared",
            application_process="Shared_AP",
            processing_unit_application="PUA_1",
        )
    )

    assert _call(calls, "create_application_process") == [("Shared_AP", [], False, "PUA_1")]
    (args,) = _call(calls, "add_models_to_application_process")
    assert args[1:] == ("Shared_AP", True)
    assert not _call(calls, "add_models")
    assert payload["optimized"] is True
    assert payload["created_processes"] == ["Shared_AP"]


def test_add_models_without_processing_unit_application_choice_adds_nothing(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch, pua_names=["PUA_1", "PUA_2"])
    paths = _model_files(tmp_path, "A.fmu")

    async def choose(_names):
        return None

    payload = json.loads(
        asyncio.run(
            model_svc.add_models(paths, "new_shared", choose_processing_unit_application=choose)
        )
    )

    assert payload["success"] is False
    assert "processing_unit_application" in payload["next_action"]
    assert not _call(calls, "add_models")
    assert not _call(calls, "create_application_process")


def test_add_models_existing_uses_only_application_process(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch, process_names=["Only_AP"])
    paths = _model_files(tmp_path, "A.fmu", "B.slx")

    async def choose(_names):
        raise AssertionError("user must not be asked")

    payload = run_ok(
        model_svc.add_models(
            paths, "existing", optimize_configuration=False, choose_application_process=choose
        )
    )

    (args,) = _call(calls, "add_models_to_application_process")
    models, target, optimize = args
    assert [analyze for _, analyze in models] == [False, True]
    assert (target, optimize) == ("Only_AP", False)
    assert payload["assignments"] == {"A": ["Only_AP"], "B": ["Only_AP"]}


def test_add_models_existing_asks_user_when_several(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch, process_names=["AP_1", "AP_2"])
    paths = _model_files(tmp_path, "A.fmu")
    offered = []

    async def choose(names):
        offered.extend(names)
        return "AP_2"

    run_ok(model_svc.add_models(paths, "existing", choose_application_process=choose))

    assert offered == ["AP_1", "AP_2"]
    assert _call(calls, "add_models_to_application_process")[0][1:] == ("AP_2", True)


def test_add_models_existing_matches_given_name_case_insensitively(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch, process_names=["AP_1", "AP_2"])
    paths = _model_files(tmp_path, "A.fmu")

    run_ok(model_svc.add_models(paths, "existing", application_process="ap_1"))

    assert _call(calls, "add_models_to_application_process")[0][1] == "AP_1"


@pytest.mark.parametrize(
    ("process_names", "requested", "expected"),
    [
        ([], None, "no application process"),
        (["AP_1", "AP_2"], None, "not selected"),
        (["AP_1"], "Missing_AP", "not found"),
    ],
)
def test_add_models_existing_errors(monkeypatch, tmp_path, process_names, requested, expected):
    calls = _record_dispatch(monkeypatch, process_names=process_names)
    paths = _model_files(tmp_path, "A.fmu")

    payload = json.loads(
        asyncio.run(model_svc.add_models(paths, "existing", application_process=requested))
    )

    assert payload["success"] is False
    assert expected in payload["error"]
    assert not _call(calls, "add_models_to_application_process")


def test_add_models_rejects_missing_and_unsupported_files(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch)
    existing = _model_files(tmp_path, "A.fmu", "notes.txt")

    missing = json.loads(
        asyncio.run(model_svc.add_models([existing[0], str(tmp_path / "Missing.slx")]))
    )
    unsupported = json.loads(asyncio.run(model_svc.add_models(existing)))

    assert missing["success"] is False and "Missing.slx" in missing["error"]
    assert unsupported["success"] is False and "notes.txt" in unsupported["error"]
    assert calls == []


def test_add_models_reports_partial_result_as_unverified(monkeypatch, tmp_path):
    calls = _record_dispatch(monkeypatch, process_names=["AP_1"])
    paths = _model_files(tmp_path, "A.fmu", "B.fmu")

    async def partial(fn, *args, **kwargs):
        calls.append((fn.__name__, args[1:]))
        if fn.__name__ == "list_application_process_names":
            return ["AP_1"]
        return {
            "application_process": "AP_1",
            "added": ["A"],
            "failed": [{"path": paths[1], "detail": "Model already present."}],
            "verified": False,
            "all_models": ["A"],
            "assignments": {"A": ["AP_1"]},
            "optimized": True,
            "optimize_detail": "",
        }

    monkeypatch.setattr(model_svc, "dispatch", partial)

    payload = json.loads(asyncio.run(model_svc.add_models(paths, "existing")))

    assert payload["success"] is True
    assert payload["verified"] is False
    assert "only 1 of 2" in payload["message"]
    assert payload["failed"][0]["detail"] == "Model already present."


def test_add_model_input_validation():
    from pydantic import ValidationError

    from sources.models.model_topology_inputs import AddModelInput

    assert AddModelInput(paths="C:/m.fmu").paths == ["C:/m.fmu"]
    assert AddModelInput(paths=["C:/m.fmu"]).application_process_mode == "per_model"
    with pytest.raises(ValidationError):
        AddModelInput(paths=[])
    with pytest.raises(ValidationError):
        AddModelInput(paths=["C:/m.fmu"], application_process="AP_1")
    with pytest.raises(ValidationError):
        AddModelInput(
            paths=["C:/m.fmu"], application_process_mode="existing", processing_unit_application="P"
        )
    with pytest.raises(ValidationError):
        AddModelInput(paths=["C:/m.fmu"], application_process_mode="shared")


def test_application_process_elicitation_offers_existing_names():
    from sources.tools.model_topology import _choose_application_process

    class _Ctx:
        async def elicit(self, message, schema):
            assert schema.model_json_schema()["properties"]["application_process"]["enum"] == [
                "AP_1",
                "AP_2",
            ]
            return SimpleNamespace(action="accept", data=schema(application_process="AP_2"))

    assert asyncio.run(_choose_application_process(_Ctx(), ["AP_1", "AP_2"])) == "AP_2"
    assert asyncio.run(_choose_application_process(None, ["AP_1", "AP_2"])) is None


def test_replace_model(fake_bridge):
    run_ok(model_svc.replace_model("CentralGatewayECU_64-bit.sic", "CentralGatewayECU_64-bit"))


def test_remove_model(fake_bridge):
    run_ok(model_svc.remove_model("CentralGatewayECU_64-bit"))


def test_analyze_models(fake_bridge):
    run_ok(model_svc.analyze_models())


def test_create_application_process(fake_bridge):
    payload = run_ok(model_svc.create_application_process())
    assert payload["provide_default_task"] is True
    assert payload["default_task_set"] is True


def test_create_application_process_without_default_task(fake_bridge):
    payload = run_ok(model_svc.create_application_process(provide_default_task=False))
    assert payload["provide_default_task"] is False
    assert payload["default_task_set"] is False
    assert "without a default task" in payload["message"]


def test_list_models(fake_bridge):
    run_ok(model_svc.list_models())


def test_list_model_connections(fake_bridge):
    payload = run_ok(model_svc.list_model_connections())
    assert payload["connections"] == []
    assert payload["count"] == 0


def test_list_model_connections_scope_direction_and_pagination(monkeypatch):
    conn, _, _ = _connection_listing_fixture()

    async def observe(fn, *args):
        if fn is model_topology_com.list_models:
            return ["A", "B", "C"]
        return fn(*args)

    monkeypatch.setattr(model_svc, "get_connection", lambda: conn)
    monkeypatch.setattr(model_svc, "dispatch_observation", observe)

    all_connections = run_ok(model_svc.list_model_connections())
    assert all_connections["count"] == 4
    pair = run_ok(model_svc.list_model_connections("A", "B"))
    assert pair["count"] == 2
    same_model = run_ok(model_svc.list_model_connections("A", "A"))
    assert same_model["count"] == 0
    outgoing = run_ok(model_svc.list_model_connections("A", direction="outgoing", limit=1))
    assert outgoing["count"] == 2
    assert outgoing["returned_count"] == 1
    assert outgoing["next_offset"] == 1
    first = outgoing["connections"][0]
    assert first["name"] == (
        "Model port block Out of model A sends data to model port block In of model B"
    )
    assert first["source"] == {
        "model_name": "A",
        "port_block_name": "Out",
        "port_block_path": "A/Sub/Out",
    }
    assert first["target"]["port_block_path"] == "B/In"
    assert first["type"] == "model_port_mapping"
    assert first["port_mappings"] == [{"source_port_path": "Speed", "target_port_path": "Speed"}]
    incoming = run_ok(model_svc.list_model_connections("A", direction="incoming"))
    assert [
        (item["source"]["port_block_path"], item["target"]["port_block_path"])
        for item in incoming["connections"]
    ] == [("C/Out", "A/In"), ("B/Unknown", "A/Unknown")]
    missing = run_raw(model_svc.list_model_connections("A", "Missing"))
    assert missing["success"] is False
    assert "Missing" in missing["error"]


def test_list_model_connections_groups_port_mappings_by_port_block():
    def end(model, block, port):
        return {
            "model_name": model,
            "port_block_name": block,
            "port_block_path": f"{model}/{block}",
            "port_path": port,
        }

    def mapping(source, target):
        return {"source": source, "target": target, "type": "model_port_mapping"}

    connections = model_svc._group_by_port_block(
        [
            mapping(end("A", "Out", "Speed"), end("B", "In", "Speed")),
            mapping(end("A", "Out", "Torque"), end("B", "In", "Torque")),
            mapping(end("B", "Out", "Speed"), end("A", "In", "Speed")),
        ]
    )

    assert [
        (
            item["source"]["port_block_path"],
            item["target"]["port_block_path"],
            [
                (port["source_port_path"], port["target_port_path"])
                for port in item["port_mappings"]
            ],
        )
        for item in connections
    ] == [
        ("A/Out", "B/In", [("Speed", "Speed"), ("Torque", "Torque")]),
        ("B/Out", "A/In", [("Speed", "Speed")]),
    ]


def test_list_model_connections_input_requires_scope_for_direction_and_pair():
    from pydantic import ValidationError
    from sources.models.model_topology_inputs import ListModelConnectionsInput

    with pytest.raises(ValidationError):
        ListModelConnectionsInput(direction="incoming")
    with pytest.raises(ValidationError):
        ListModelConnectionsInput(other_model_name="B")


def test_optimize_application_process_configuration(monkeypatch):
    calls = _record_dispatch(monkeypatch, process_names=["AP_1", "AP_2", "AP_3"])

    payload = run_ok(model_svc.optimize_application_process_configuration(["ap_1", "AP_3", "AP_1"]))

    assert _call(calls, "optimize_application_processes") == [(["AP_1", "AP_3"],)]
    assert payload["application_processes"] == ["AP_1", "AP_3"]


def test_optimize_application_process_configuration_rejects_unknown_name(monkeypatch):
    calls = _record_dispatch(monkeypatch, process_names=["AP_1"])

    payload = run_raw(model_svc.optimize_application_process_configuration(["AP_1", "Missing"]))

    assert payload["success"] is False
    assert "Missing" in payload["error"]
    assert not _call(calls, "optimize_application_processes")


def test_server_instructions_recommend_optimize_after_model_connection_changes():
    from sources.server.app import mcp

    section = mcp.instructions.split("## MODEL COMMUNICATION CHANGES", 1)[1].split("##", 1)[0]
    assert "`optimize_application_process_configuration`" in section
    assert "RECOMMEND" in section


def test_optimize_application_processes_issues_one_com_call(monkeypatch):
    ap_1 = SimpleNamespace(Name="AP_1", Roles=["ApplicationProcess"])
    ap_2 = SimpleNamespace(Name="AP_2", Roles=["ApplicationProcess"])
    optimized = []
    connection = SimpleNamespace(
        relations=SimpleNamespace(Item=lambda _name: _pua_relation([ap_1, ap_2])),
        algorithms=SimpleNamespace(OptimizeConfiguration=optimized.append),
    )
    monkeypatch.setattr(model_topology_com, "_com_array", list)

    assert model_topology_com.optimize_application_processes(connection, ["AP_2"]) == {
        "optimized": ["AP_2"]
    }
    assert optimized == [[ap_2]]
    missing = model_topology_com.optimize_application_processes(connection, ["AP_3"])
    assert missing["error"] is True and "AP_3" in missing["detail"]
    assert len(optimized) == 1


def test_add_model_to_signal_chain(fake_bridge):
    run_ok(model_svc.add_model_to_signal_chain("demosmd_io"))


def test_add_model_port_block_to_signal_chain(fake_bridge):
    run_ok(model_svc.add_model_port_block_to_signal_chain("demosmd_io", "In1"))


def test_list_model_port_blocks(fake_bridge):
    payload = run_ok(model_svc.list_model_port_blocks("demosmd_io"))
    assert payload["count"] == 2


def test_list_model_ports(fake_bridge):
    payload = run_ok(model_svc.list_model_ports("demosmd_io"))
    assert payload["count"] == 2
    assert payload["ports"][0]["port_block_name"] == "In1"
    assert payload["ports"][0]["port_type"] == 2


def test_list_model_ports_scoped_to_one_port_block(fake_bridge):
    payload = run_ok(model_svc.list_model_ports("demosmd_io", "In1"))
    assert payload["port_blocks_scanned"] == ["In1"]


def test_list_model_ports_rejects_unknown_port_block(fake_bridge):
    payload = run_raw(model_svc.list_model_ports("demosmd_io", "NoSuchBlock"))
    assert payload["success"] is False
    assert "NoSuchBlock" in payload["error"]


def test_list_model_ports_paginates_only_leaf_ports(fake_bridge):
    payload = run_ok(model_svc.list_model_ports("demosmd_io", offset=1, limit=1))

    assert payload["count"] == 2
    assert [port["name"] for port in payload["ports"]] == ["In1", "Out1"]
    assert [port["port_path"] for port in payload["leaf_ports"]] == ["Bus/Speed"]
    assert payload["leaf_ports_page"] == {
        "total_count": 3,
        "returned_count": 1,
        "offset": 1,
        "limit": 1,
        "next_offset": 2,
    }


def test_connect_model_port_to_model_port(fake_bridge):
    payload = run_ok(
        model_svc.connect_model_port_to_model_port(
            "demosmd_io", "Out1", "Bus/Speed", "EngineAndBodyECUs_64-bit", "In1", "data1"
        )
    )

    assert payload["status"] == "compatible"
    assert payload["verified"] is True
    assert payload["warnings"] == []
    assert payload["source"]["full_path"] == "demosmd_io/Out1/Bus/Speed"


def test_connect_model_port_to_model_port_reports_ui_warning_text(fake_bridge):
    payload = run_ok(
        model_svc.connect_model_port_to_model_port(
            "demosmd_io", "FIR", "Output", "demosmd_io", "FIR", "Input"
        )
    )

    assert payload["status"] == "warning"
    assert payload["warnings"] == [
        {
            "message": (
                "Model port mapping: Invalid connection between data port blocks of same model"
            ),
            "effect": "Generate no code",
        }
    ]


def test_connect_model_port_to_model_port_returns_refusal_unchanged(fake_bridge):
    payload = run_raw(
        model_svc.connect_model_port_to_model_port(
            "demosmd_io", "Out1", "refused", "EngineAndBodyECUs_64-bit", "In1", "data1"
        )
    )

    assert payload["success"] is False
    assert payload["status"] == "error"
    assert payload["error_code"] == "MAPPING_REFUSED"
    assert payload["retryable"] is False
    assert payload["configurationdesk_message"] == (
        "ConnectObjects\r\nConnectObjects: Cannot connect \r\n; HResult; "
    )
    assert payload["error"] == "ConfigurationDesk refused to connect."


def test_link_warnings_ignore_new_conflicts_of_other_elements():
    result = {
        "source": {"port_name": "Output"},
        "target": {"port_name": "Input"},
        "new_conflicts": [
            {"name": "Unrelated", "context": "Function block", "effect": "", "children": []}
        ],
    }

    assert model_svc._link_warnings(result) == []


# ── COM-layer behavior (model_topology_com) ────────────────────────────────


class _FakeCollection:
    def __init__(self, items):
        self._items = list(items)
        self.Count = len(self._items)

    def Item(self, index):
        if index == 0:
            return self._items[0]
        if 1 <= index <= len(self._items):
            return self._items[index - 1]
        return self._items[index]

    def __iter__(self):
        return iter(self._items)


def test_resolve_processing_unit_application_recovers_when_hardware_exists():
    exec_app = SimpleNamespace(Name="RestbusApp", Roles=["ExecutableApplication"])
    container = SimpleNamespace(Name="Container", Roles=["SomethingElse"])
    processing_unit = SimpleNamespace(
        Name="ProcessingUnitApplication", Roles=["ProcessingUnitApplication"]
    )

    class _FakeRelation:
        def GetTopNodes(self):
            return _FakeCollection([exec_app])

        def GetElements(self, parent):
            if parent is exec_app:
                return _FakeCollection([container])
            if parent is container:
                return _FakeCollection([processing_unit])
            return _FakeCollection([])

    pua, detail = model_topology_com._resolve_processing_unit_application(
        SimpleNamespace(),
        _FakeRelation(),
    )

    assert pua is processing_unit
    assert detail == ""


def test_resolve_processing_unit_application_still_fails_without_processing_unit():
    exec_app = SimpleNamespace(Name="RestbusApp", Roles=["ExecutableApplication"])

    class _FakeRelation:
        def GetTopNodes(self):
            return _FakeCollection([exec_app])

        def GetElements(self, _parent):
            return _FakeCollection([])

    pua, detail = model_topology_com._resolve_processing_unit_application(
        SimpleNamespace(),
        _FakeRelation(),
    )

    assert pua is None
    assert "No ProcessingUnitApplication is available under the executable application" in detail


def _pua_relation(puas):
    exec_app = SimpleNamespace(Name="RestbusApp", Roles=["ExecutableApplication"])

    class _FakeRelation:
        def GetTopNodes(self):
            return _FakeCollection([exec_app])

        def GetElements(self, parent):
            return _FakeCollection(puas if parent is exec_app else [])

    return _FakeRelation()


def test_resolve_processing_unit_application_by_name():
    pua_1 = SimpleNamespace(Name="PUA_1", Roles=["ProcessingUnitApplication"])
    pua_2 = SimpleNamespace(Name="PUA_2", Roles=["ProcessingUnitApplication"])

    pua, detail = model_topology_com._resolve_processing_unit_application(
        SimpleNamespace(), _pua_relation([pua_1, pua_2]), "pua_2"
    )

    assert pua is pua_2
    assert detail == ""


def test_resolve_processing_unit_application_requires_name_when_several_exist():
    puas = [SimpleNamespace(Name=f"PUA_{i}", Roles=["ProcessingUnitApplication"]) for i in (1, 2)]

    pua, detail = model_topology_com._resolve_processing_unit_application(
        SimpleNamespace(), _pua_relation(puas)
    )

    assert pua is None
    assert "PUA_1, PUA_2" in detail


def test_resolve_processing_unit_application_reports_unknown_name():
    puas = [SimpleNamespace(Name="PUA_1", Roles=["ProcessingUnitApplication"])]

    pua, detail = model_topology_com._resolve_processing_unit_application(
        SimpleNamespace(), _pua_relation(puas), "Missing"
    )

    assert pua is None
    assert "'Missing' not found" in detail


# ── Processing unit application selection policy (service layer) ──────────


def _set_pua_names(monkeypatch, *name_lists):
    """Make successive list_processing_unit_application_names calls return *name_lists*."""
    from tests import _fake_bridge

    returns = _fake_bridge.dispatch_returns()
    sequence = iter(name_lists)
    calls = []

    async def fake_dispatch(fn, *args, **kwargs):
        name = fn.__name__
        calls.append(name)
        if name == "list_processing_unit_application_names":
            return next(sequence)
        handler = returns[name]
        return handler(*args[1:]) if callable(handler) else handler

    monkeypatch.setattr(model_svc, "dispatch", fake_dispatch)
    monkeypatch.setattr(model_svc, "get_connection", lambda: SimpleNamespace())
    return calls


def test_create_application_process_creates_processing_unit_application_when_none(monkeypatch):
    calls = _set_pua_names(monkeypatch, [], ["ProcessingUnitApplication"])

    payload = run_ok(model_svc.create_application_process())

    assert "add_processing_unit_application" in calls
    assert payload["processing_unit_application"] == "ProcessingUnitApplication"
    assert payload["processing_unit_application_created"] is True


def test_create_application_process_uses_single_processing_unit_application(monkeypatch):
    calls = _set_pua_names(monkeypatch, ["PUA_1"])

    payload = run_ok(model_svc.create_application_process())

    assert "add_processing_unit_application" not in calls
    assert payload["processing_unit_application"] == "PUA_1"
    assert payload["processing_unit_application_created"] is False


def test_create_application_process_requires_choice_when_several(monkeypatch):
    _set_pua_names(monkeypatch, ["PUA_1", "PUA_2"])

    payload = json.loads(asyncio.run(model_svc.create_application_process()))

    assert payload["success"] is False
    assert "processing_unit_application" in payload["next_action"]


def test_select_processing_unit_application_asks_user_when_several(monkeypatch):
    _set_pua_names(monkeypatch, ["PUA_1", "PUA_2"])
    offered = []

    async def choose(names):
        offered.extend(names)
        return "PUA_2"

    name, error = asyncio.run(model_svc.select_processing_unit_application(choose))

    assert offered == ["PUA_1", "PUA_2"]
    assert (name, error) == ("PUA_2", None)


@pytest.mark.parametrize("names", [[], ["PUA_1"]])
def test_select_processing_unit_application_does_not_ask_user(monkeypatch, names):
    _set_pua_names(monkeypatch, names)

    async def choose(_names):
        raise AssertionError("user must not be asked")

    name, error = asyncio.run(model_svc.select_processing_unit_application(choose))

    assert error is None
    assert name == (names[0] if names else None)


def test_select_processing_unit_application_fails_without_answer(monkeypatch):
    _set_pua_names(monkeypatch, ["PUA_1", "PUA_2"])

    async def choose(_names):
        return None

    name, error = asyncio.run(model_svc.select_processing_unit_application(choose))

    assert name is None
    assert json.loads(error)["success"] is False


def test_processing_unit_application_elicitation_offers_existing_names():
    from sources.tools.model_topology import _choose_processing_unit_application

    class _Ctx:
        async def elicit(self, message, schema):
            assert schema.model_json_schema()["properties"]["processing_unit_application"][
                "enum"
            ] == ["PUA_1", "PUA_2"]
            return SimpleNamespace(
                action="accept", data=schema(processing_unit_application="PUA_1")
            )

    assert asyncio.run(_choose_processing_unit_application(_Ctx(), ["PUA_1", "PUA_2"])) == "PUA_1"


# ── Model port block hierarchy (subsystems) ────────────────────────────────


class _Props:
    def __init__(self, names):
        self._handles = [SimpleNamespace(Name=name, Value=None) for name in names]
        self.Count = len(self._handles)

    def Item(self, index):
        return self._handles[index]


class _TopologyNode:
    """Model topology node exposing a property set like the real COM objects."""

    def __init__(self, name, props, children=()):
        self.Name = name
        self.Properties = _Props(props)
        self.IsInApplication = False
        self._children = list(children)

    def __iter__(self):
        return iter(self._children)

    def Item(self, key):
        for child in self._children:
            if child.Name == key:
                return child
        raise KeyError(key)


_SUBSYSTEM_PROPS = ["Name"]
_BLOCK_PROPS = ["Name", "Source type", "Source name", "Path", "BlockID", "Description"]
_PORT_PROPS = ["Name", "SignalID", "Description", "PortType", "DataType", "DataWidth"]


def _demosmd_connection():
    """Mirror the live demosmd_io topology: 'Wavetable' at root and in 'Subsystem'."""

    def block(name, ports):
        return _TopologyNode(name, _BLOCK_PROPS, [_TopologyNode(p, _PORT_PROPS) for p in ports])

    root_wavetable = block("Wavetable", ["Wavetable Period", "Amplitude"])
    nested_wavetable = block("Wavetable", ["Wavetable Period", "Amplitude"])
    model = _TopologyNode(
        "demosmd_io",
        ["Name", "Source type"],
        [
            block("Mass displacement", ["Voltage"]),
            root_wavetable,
            _TopologyNode("Subsystem", _SUBSYSTEM_PROPS, [nested_wavetable]),
            _TopologyNode("info", _SUBSYSTEM_PROPS),
        ],
    )
    mt = _TopologyNode("mt", [], [model])
    return SimpleNamespace(model_topology=mt), root_wavetable, nested_wavetable


def test_list_model_port_blocks_recurses_into_subsystems():
    conn, _root, _nested = _demosmd_connection()

    blocks = model_topology_com.list_model_port_blocks(conn, "demosmd_io")

    assert blocks == [
        {
            "name": "Mass displacement",
            "path": "demosmd_io/Mass displacement",
            "identifier": "Mass displacement",
        },
        {"name": "Wavetable", "path": "demosmd_io/Wavetable", "identifier": "demosmd_io/Wavetable"},
        {
            "name": "Wavetable",
            "path": "demosmd_io/Subsystem/Wavetable",
            "identifier": "demosmd_io/Subsystem/Wavetable",
        },
    ]


def test_list_model_ports_by_bare_name_reports_every_hierarchy_level():
    conn, _root, _nested = _demosmd_connection()

    result = model_topology_com.list_model_ports(conn, "demosmd_io", "Wavetable")

    assert result["port_blocks_scanned"] == [
        "demosmd_io/Wavetable",
        "demosmd_io/Subsystem/Wavetable",
    ]
    assert {port["port_block_path"] for port in result["ports"]} == {
        "demosmd_io/Wavetable",
        "demosmd_io/Subsystem/Wavetable",
    }


def test_list_model_ports_does_not_treat_subsystem_as_port_block():
    conn, _root, _nested = _demosmd_connection()

    result = model_topology_com.list_model_ports(conn, "demosmd_io", "Subsystem")

    assert result["reason"] == "model_port_block_not_found"


def test_add_model_port_block_rejects_name_shared_across_hierarchy_levels():
    conn, root, nested = _demosmd_connection()

    result = model_topology_com.add_model_port_block_to_signal_chain(
        conn, "demosmd_io", "Wavetable"
    )

    assert result["reason"] == "ambiguous_model_port_block_hierarchy"
    assert result["candidates"] == ["demosmd_io/Wavetable", "demosmd_io/Subsystem/Wavetable"]
    assert root.IsInApplication is False
    assert nested.IsInApplication is False


def test_add_model_port_block_by_path_enables_only_that_block():
    conn, root, nested = _demosmd_connection()

    result = model_topology_com.add_model_port_block_to_signal_chain(
        conn, "demosmd_io", "Subsystem/Wavetable"
    )

    assert result["port_block_path"] == "demosmd_io/Subsystem/Wavetable"
    assert nested.IsInApplication is True
    assert root.IsInApplication is False


def test_list_model_port_blocks_service_flags_ambiguous_names(fake_bridge, monkeypatch):
    blocks = [
        {"name": "Wavetable", "path": "demosmd_io/Wavetable", "identifier": "demosmd_io/Wavetable"},
        {
            "name": "Wavetable",
            "path": "demosmd_io/Subsystem/Wavetable",
            "identifier": "demosmd_io/Subsystem/Wavetable",
        },
    ]

    async def fake_observation(*_args, **_kwargs):
        return blocks

    monkeypatch.setattr(model_svc, "dispatch_observation", fake_observation)

    payload = run_ok(model_svc.list_model_port_blocks("demosmd_io"))

    assert payload["port_blocks"] == ["demosmd_io/Wavetable", "demosmd_io/Subsystem/Wavetable"]
    assert payload["ambiguous_names"] == {
        "Wavetable": ["demosmd_io/Wavetable", "demosmd_io/Subsystem/Wavetable"]
    }


# ── Model port → model port connections (COM layer) ──────────────────────────

_GROUP_PROPS = ["Name"]
_REFUSAL = "ConnectObjects\r\nConnectObjects: Cannot connect \r\n; HResult; "


class _ComError(Exception):
    """Shape of the pywintypes.com_error ConfigurationDesk raises from ConnectObjects."""

    def __init__(self, description):
        self.excepinfo = (0, "ConfigurationDeskAutomationCore", description, None, 0, -1)
        super().__init__(-2147352567, "Exception occurred.", self.excepinfo, None)


class _Port(_TopologyNode):
    def __init__(self, name):
        super().__init__(name, _PORT_PROPS)
        self.ConnectedObjects = []


def _connection_listing_fixture():
    class Port(_Port):
        def __init__(self, name, port_type):
            super().__init__(name)
            self.Links = []
            next(p for p in self.Properties._handles if p.Name == "PortType").Value = port_type

        def Equals(self, other):
            return self is other

    def block(name, port):
        return _TopologyNode(name, _BLOCK_PROPS, [port])

    a_out, a_in, a_unknown = Port("Speed", 3), Port("Torque", 2), Port("Other", 7)
    b_in, b_unknown = Port("Speed", 2), Port("Other", 8)
    c_in, c_out = Port("Speed", 2), Port("Torque", 3)
    external = Port("Hardware", 2)
    a = _TopologyNode(
        "A",
        ["Name", "Source type"],
        [
            _TopologyNode("Sub", _SUBSYSTEM_PROPS, [block("Out", a_out)]),
            block("In", a_in),
            block("Unknown", a_unknown),
        ],
    )
    b = _TopologyNode(
        "B", ["Name", "Source type"], [block("In", b_in), block("Unknown", b_unknown)]
    )
    c = _TopologyNode("C", ["Name", "Source type"], [block("In", c_in), block("Out", c_out)])

    def link(first, second):
        item = SimpleNamespace(First=first, Second=second)
        first.Links.append(item)
        second.Links.append(item)

    link(b_in, a_out)
    link(a_out, c_in)
    link(a_in, c_out)
    link(a_unknown, b_unknown)
    link(a_out, external)
    return SimpleNamespace(model_topology=_TopologyNode("mt", [], [a, b, c])), a_out, b_in


def test_list_model_connections_reads_links_once_and_derives_direction():
    conn, _, _ = _connection_listing_fixture()
    result = model_topology_com.list_model_connections(conn)

    assert len(result) == 4
    first = result[0]
    assert first["type"] == "model_port_mapping"
    assert first["source"]["full_path"] == "A/Sub/Out/Speed"
    assert first["target"]["full_path"] == "B/In/Speed"
    assert first["name"] == "A/Sub/Out/Speed -> B/In/Speed"
    assert "B/Unknown/Other -> A/Unknown/Other" in {item["name"] for item in result}
    assert len(model_topology_com.list_model_connections(conn, "B")) == 2


def test_list_model_connections_surfaces_com_failure():
    conn, port, _ = _connection_listing_fixture()

    class BrokenLinks:
        def __iter__(self):
            raise RuntimeError("link read failed")

    port.Links = BrokenLinks()
    with pytest.raises(RuntimeError, match="link read failed"):
        model_topology_com.list_model_connections(conn)


def test_list_model_connections_same_model_pair(monkeypatch):
    conn, a_out, _ = _connection_listing_fixture()
    a_in = conn.model_topology.Item("A").Item("In").Item("Torque")
    link = SimpleNamespace(First=a_in, Second=a_out)
    a_in.Links.append(link)
    a_out.Links.append(link)

    async def observe(fn, *args):
        if fn is model_topology_com.list_models:
            return ["A", "B", "C"]
        return fn(*args)

    monkeypatch.setattr(model_svc, "get_connection", lambda: conn)
    monkeypatch.setattr(model_svc, "dispatch_observation", observe)
    result = run_ok(model_svc.list_model_connections("A", "A"))
    assert result["count"] == 1
    assert result["connections"][0]["source"]["model_name"] == "A"
    assert result["connections"][0]["target"]["model_name"] == "A"


def _xml_item(name, context="", effect="", prop="", value="", children=()):
    columns = "".join(
        f'<Column Name="{column}" Value="{text}" />'
        for column, text in (
            ("Name", name),
            ("Context", context),
            ("Property", prop),
            ("Value", value),
            ("Suggested Values", ""),
            ("Effect", effect),
        )
    )
    return f"<Item>{columns}{''.join(children)}</Item>"


class _FakeConnectApplication:
    """ActiveApplication + Algorithms fake: links ports and exports conflicts as XML."""

    def __init__(self, models, block_of, refuse=False):
        self.models = models
        self.block_of = block_of
        self.refuse = refuse
        self.connect_calls = 0
        self.links = []

    def ConnectObjects(self, first, second):
        self.connect_calls += 1
        if self.refuse:
            raise _ComError(_REFUSAL)
        first.ConnectedObjects.append(second)
        second.ConnectedObjects.append(first)
        for port in (first, second):
            self.block_of[id(port)].IsInApplication = True
        self.links.append((first, second))

    def ExportConflictsToXML(self, path, infos, group):
        assert (infos, group) == ([], "")
        conflicts = [
            _xml_item(
                "No application process",
                context="Application process",
                effect="Abort build",
                children=[_xml_item("ProcessingUnitApplication")],
            )
        ]
        for first, second in self.links:
            model_of = {id(p): m for m, ports in self.models.items() for p in ports}
            if model_of[id(first)] == model_of[id(second)]:
                ports = [
                    _xml_item(p.Name, prop="Model", value=model_of[id(p)]) for p in (first, second)
                ]
                conflicts.append(
                    _xml_item(
                        "Invalid connection between data port blocks of same model",
                        context="Model port mapping",
                        effect="Generate no code",
                        children=[
                            _xml_item(
                                f"Mapping line ({first.Name} - {second.Name})", children=ports
                            )
                        ],
                    )
                )
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"<Top>{_xml_item('Model', children=conflicts)}</Top>")


def _connect_fixture(refuse=False):
    """M1: nested port groups and two same-level 'FIR' model port blocks; M2: 'In' at two levels."""
    speed, gear = _Port("Speed"), _Port("Gear")
    fir_in, fir_out = _Port("Input"), _Port("Output")
    m2_root_in, m2_sub_in = _Port("data1"), _Port("data1")

    def block(name, children):
        return _TopologyNode(name, _BLOCK_PROPS, children)

    out_block = block(
        "Out",
        [_TopologyNode("Bus", _GROUP_PROPS, [_TopologyNode("Inner", _GROUP_PROPS, [speed, gear])])],
    )
    fir_in_block, fir_out_block = block("FIR", [fir_in]), block("FIR", [fir_out])
    m2_root_block, m2_sub_block = block("In", [m2_root_in]), block("In", [m2_sub_in])
    m2_root_block.IsInApplication = True
    m1 = _TopologyNode("M1", ["Name", "Source type"], [out_block, fir_in_block, fir_out_block])
    m2 = _TopologyNode(
        "M2",
        ["Name", "Source type"],
        [m2_root_block, _TopologyNode("Sub", _SUBSYSTEM_PROPS, [m2_sub_block])],
    )
    block_of = {
        id(speed): out_block,
        id(gear): out_block,
        id(fir_in): fir_in_block,
        id(fir_out): fir_out_block,
        id(m2_root_in): m2_root_block,
        id(m2_sub_in): m2_sub_block,
    }
    models = {"M1": [speed, gear, fir_in, fir_out], "M2": [m2_root_in, m2_sub_in]}
    app = _FakeConnectApplication(models, block_of, refuse=refuse)
    conn = SimpleNamespace(
        model_topology=_TopologyNode("mt", [], [m1, m2]), active=app, algorithms=app
    )
    ports = SimpleNamespace(speed=speed, fir_in=fir_in, fir_out=fir_out, m2_root_in=m2_root_in)
    return conn, app, ports


def test_connect_nested_port_to_other_model_without_conflicts():
    conn, _app, ports = _connect_fixture()

    result = model_topology_com.connect_model_port_to_model_port(
        conn, "M1", "Out", "Bus/Inner/Speed", "M2", "M2/In", "data1"
    )

    assert result["connected"] is True
    assert result["new_conflicts"] == []
    assert result["source"] == {
        "model_name": "M1",
        "port_block_path": "M1/Out",
        "port_path": "Bus/Inner/Speed",
        "port_name": "Speed",
        "full_path": "M1/Out/Bus/Inner/Speed",
    }
    assert ports.speed.ConnectedObjects == [ports.m2_root_in]
    assert result["blocks_added_to_signal_chain"] == ["M1/Out"]


def test_connect_same_model_reports_only_the_new_link_conflict():
    conn, _app, _ports = _connect_fixture()

    result = model_topology_com.connect_model_port_to_model_port(
        conn, "M1", "FIR", "Output", "M1", "FIR", "Input"
    )

    assert result["connected"] is True
    [conflict] = result["new_conflicts"]
    assert conflict["context_set"] == "Model"
    assert conflict["name"] == "Invalid connection between data port blocks of same model"
    assert conflict["context"] == "Model port mapping"
    assert conflict["effect"] == "Generate no code"
    assert result["target"]["port_block_path"] == "M1/FIR"


def test_connect_returns_configurationdesk_refusal_unchanged():
    conn, app, ports = _connect_fixture(refuse=True)

    result = model_topology_com.connect_model_port_to_model_port(
        conn, "M1", "FIR", "Input", "M1", "FIR", "Input"
    )

    assert result["reason"] == "connect_refused"
    assert result["configurationdesk_message"] == _REFUSAL
    assert app.connect_calls == 1
    assert ports.fir_in.ConnectedObjects == []


def test_connect_preserves_created_link_when_second_conflict_export_fails(monkeypatch):
    conn, app, ports = _connect_fixture()
    export_calls = []

    def export_conflicts(_connection):
        export_calls.append(True)
        if len(export_calls) == 2:
            raise _ComError("Conflict export failed")
        return []

    monkeypatch.setattr(model_topology_com, "export_conflict_tree", export_conflicts)

    result = model_topology_com.connect_model_port_to_model_port(
        conn, "M1", "Out", "Bus/Inner/Speed", "M2", "M2/In", "data1"
    )

    assert result["connected"] is True
    assert result["conflicts_read_error"] == "Conflict export failed"
    assert result["blocks_added_to_signal_chain"] == ["M1/Out"]
    assert "error" not in result
    assert "new_conflicts" not in result
    assert ports.speed.ConnectedObjects == [ports.m2_root_in]
    assert app.connect_calls == 1
    assert len(export_calls) == 2


@pytest.mark.parametrize("verified", [True, False])
def test_connect_service_reports_conflict_read_failure_without_connection_error(
    fake_bridge, monkeypatch, verified
):
    from tests._fake_bridge import dispatch_returns

    result = dispatch_returns()["connect_model_port_to_model_port"](
        "demosmd_io", "Out1", "Speed", "EngineAndBodyECUs_64-bit", "In1", "data1"
    )
    del result["new_conflicts"]
    result.update(connected=verified, conflicts_read_error="Conflict export failed")

    async def dispatch_result(*_args, **_kwargs):
        return result

    monkeypatch.setattr(model_svc, "dispatch", dispatch_result)

    payload = run_ok(
        model_svc.connect_model_port_to_model_port(
            "demosmd_io", "Out1", "Speed", "EngineAndBodyECUs_64-bit", "In1", "data1"
        )
    )

    assert payload["verified"] is verified
    assert payload["status"] == "unknown"
    assert payload["conflicts_read_error"] == "Conflict export failed"
    assert "conflicts could not be read" in payload["message"]
    assert "Do not repeat the connection" in payload["note"]
    assert payload["source"] == result["source"]
    assert payload["target"] == result["target"]


@pytest.mark.parametrize(
    "failure",
    [
        _ComError("The object invoked has disconnected from its clients."),
        RuntimeError("Unexpected connection failure"),
    ],
)
def test_connect_propagates_non_refusal_exceptions(monkeypatch, failure):
    conn, app, ports = _connect_fixture()

    def fail_connect(_first, _second):
        raise failure

    monkeypatch.setattr(app, "ConnectObjects", fail_connect)
    monkeypatch.setattr(model_topology_com, "export_conflict_tree", lambda _conn: [])

    with pytest.raises(type(failure)) as raised:
        model_topology_com.connect_model_port_to_model_port(
            conn, "M1", "Out", "Bus/Inner/Speed", "M2", "M2/In", "data1"
        )

    assert raised.value is failure
    assert ports.speed.ConnectedObjects == []


def test_connect_service_uses_normal_error_handling_for_non_refusal(fake_bridge, monkeypatch):
    async def fail_dispatch(*_args, **_kwargs):
        raise _ComError("The object invoked has disconnected from its clients.")

    monkeypatch.setattr(model_svc, "dispatch", fail_dispatch)

    payload = run_raw(
        model_svc.connect_model_port_to_model_port(
            "demosmd_io", "Out1", "Speed", "EngineAndBodyECUs_64-bit", "In1", "data1"
        )
    )

    assert payload["success"] is False
    assert payload["error_code"] != "MAPPING_REFUSED"
    assert "disconnected from its clients" in payload["error"]
    assert "configurationdesk_message" not in payload


@pytest.mark.parametrize("port_path", ["Bus/Missing", "Bus/Inner", "Bus"])
def test_connect_rejects_port_path_that_is_not_a_model_port(port_path):
    conn, app, _ports = _connect_fixture()

    result = model_topology_com.connect_model_port_to_model_port(
        conn, "M1", "Out", port_path, "M2", "M2/In", "data1"
    )

    assert result["reason"] == "model_port_not_found"
    assert result["endpoint"] == "source"
    assert result["available_port_paths"] == ["Bus/Inner/Speed", "Bus/Inner/Gear"]
    assert app.connect_calls == 0


def test_connect_rejects_block_name_shared_across_hierarchy_levels():
    conn, app, _ports = _connect_fixture()

    result = model_topology_com.connect_model_port_to_model_port(
        conn, "M1", "Out", "Bus/Inner/Speed", "M2", "In", "data1"
    )

    assert result["reason"] == "ambiguous_model_port_block_hierarchy"
    assert result["endpoint"] == "target"
    assert result["candidates"] == ["M2/In", "M2/Sub/In"]
    assert app.connect_calls == 0


def test_list_model_ports_adds_leaf_ports_nested_in_port_groups():
    conn, _app, _ports = _connect_fixture()

    result = model_topology_com.list_model_ports(conn, "M1", "Out")

    assert [port["name"] for port in result["ports"]] == ["Bus"]
    assert result["count"] == 1
    assert [
        (port["port_path"], port["full_path"], port["port_block_path"])
        for port in result["leaf_ports"]
    ] == [
        ("Bus/Inner/Speed", "M1/Out/Bus/Inner/Speed", "M1/Out"),
        ("Bus/Inner/Gear", "M1/Out/Bus/Inner/Gear", "M1/Out"),
    ]


# ── Model port block → model port block connections ──────────────────────────────

_INPORT, _OUTPORT = 2, 3


class _DirectedPort(_TopologyNode):
    def __init__(self, name, port_type):
        super().__init__(name, _PORT_PROPS)
        for handle in self.Properties._handles:
            if handle.Name == "PortType":
                handle.Value = port_type
        self.port_type = port_type
        self.ConnectedObjects = []


def _leaves(node):
    if isinstance(node, _DirectedPort):
        yield node
        return
    for child in node:
        yield from _leaves(child)


class _FakeAutoApplication:
    """Algorithms fake: pairs ports by name like ConnectObjectsAutomatically, exports conflicts."""

    def __init__(self, block_of, width_mismatch=()):
        self.block_of = block_of
        self.width_mismatch = set(width_mismatch)
        self.calls = 0
        self.links = []

    def ConnectObjectsAutomatically(self, first, second, connection_type):
        assert connection_type == ""
        self.calls += 1
        created = []
        for a in _leaves(first):
            for b in _leaves(second):
                if a.Name != b.Name or a.port_type == b.port_type:
                    continue
                inport = a if a.port_type == _INPORT else b
                if inport.ConnectedObjects:
                    continue
                a.ConnectedObjects.append(b)
                b.ConnectedObjects.append(a)
                for port in (a, b):
                    self.block_of[id(port)].IsInApplication = True
                self.links.append((a, b))
                created.append(SimpleNamespace(First=a, Second=b))
        return created

    def ExportConflictsToXML(self, path, infos, group):
        conflicts = [
            _xml_item(
                "Mismatching data width",
                context="Model port mapping",
                effect="Warning during build",
                children=[
                    _xml_item(
                        f"Mapping line ({a.Name} - {b.Name})",
                        children=[_xml_item(p.Name, prop="Data width", value="1") for p in (a, b)],
                    )
                ],
            )
            for a, b in self.links
            if a.Name in self.width_mismatch
        ]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"<Top>{_xml_item('Model', children=conflicts)}</Top>")


def _block_fixture(width_mismatch=()):
    """MO/Data Outport and MI/Data Inport with differently ordered nested groups; FMU/FIR twice."""

    def block(name, children, in_application=False):
        node = _TopologyNode(name, _BLOCK_PROPS, children)
        node.IsInApplication = in_application
        return node

    def group(name, children):
        return _TopologyNode(name, _GROUP_PROPS, children)

    out = {n: _DirectedPort(n, _OUTPORT) for n in ("Speed", "Rpm", "Gear")}
    inp = {n: _DirectedPort(n, _INPORT) for n in ("Gear", "Speed", "Torque")}
    fir_in, fir_out = _DirectedPort("Input", _INPORT), _DirectedPort("Output", _OUTPORT)
    out_block = block(
        "Data Outport",
        [
            group(
                "StrucPort",
                [group("BusA", [out["Speed"], out["Rpm"]]), group("BusB", [out["Gear"]])],
            )
        ],
    )
    in_block = block(
        "Data Inport",
        [
            group(
                "StrucPort",
                [group("BusB", [inp["Gear"]]), group("BusA", [inp["Speed"], inp["Torque"]])],
            )
        ],
        in_application=True,
    )
    fir_in_block, fir_out_block = block("FIR", [fir_in]), block("FIR", [fir_out])
    block_of = {id(p): out_block for p in out.values()}
    block_of.update({id(p): in_block for p in inp.values()})
    block_of.update({id(fir_in): fir_in_block, id(fir_out): fir_out_block})
    app = _FakeAutoApplication(block_of, width_mismatch)
    mt = _TopologyNode(
        "mt",
        [],
        [
            _TopologyNode("MO", ["Name", "Source type"], [out_block]),
            _TopologyNode("MI", ["Name", "Source type"], [in_block]),
            _TopologyNode("FMU", ["Name", "Source type"], [fir_in_block, fir_out_block]),
        ],
    )
    return (
        SimpleNamespace(model_topology=mt, algorithms=app),
        app,
        SimpleNamespace(out=out, inp=inp),
    )


def _connect_blocks(conn, source, target):
    """source/target: (model, model port block, group_path, direction)."""
    return model_topology_com.connect_model_port_block_to_model_port_block(conn, *source, *target)


_MO = ("MO", "Data Outport", "", None)
_MI = ("MI", "Data Inport", "", None)


def test_connect_blocks_pairs_ports_by_name_through_nested_groups():
    conn, _app, ports = _block_fixture(width_mismatch=("Speed",))

    result = _connect_blocks(conn, _MO, _MI)

    assert [(link["source_port"], link["target_port"]) for link in result["links"]] == [
        ("MO/Data Outport/StrucPort/BusA/Speed", "MI/Data Inport/StrucPort/BusA/Speed"),
        ("MO/Data Outport/StrucPort/BusB/Gear", "MI/Data Inport/StrucPort/BusB/Gear"),
    ]
    assert all(link["connected"] for link in result["links"])
    assert result["unconnected_ports"] == [
        {
            "side": "source",
            "port": "MO/Data Outport/StrucPort/BusA/Rpm",
            "already_connected": False,
        },
        {
            "side": "target",
            "port": "MI/Data Inport/StrucPort/BusA/Torque",
            "already_connected": False,
        },
    ]
    assert (result["source"]["direction"], result["target"]["direction"]) == ("outport", "inport")
    assert result["blocks_added_to_signal_chain"] == ["MO/Data Outport"]
    [conflict] = result["new_conflicts"]
    assert conflict["name"] == "Mismatching data width"
    assert ports.out["Speed"].ConnectedObjects == [ports.inp["Speed"]]


def test_connect_blocks_in_reverse_order_reports_ports_per_side():
    conn, _app, _ports = _block_fixture()

    result = _connect_blocks(conn, _MI, _MO)

    assert [(link["source_port"], link["target_port"]) for link in result["links"]] == [
        ("MI/Data Inport/StrucPort/BusB/Gear", "MO/Data Outport/StrucPort/BusB/Gear"),
        ("MI/Data Inport/StrucPort/BusA/Speed", "MO/Data Outport/StrucPort/BusA/Speed"),
    ]


def test_connect_blocks_twice_creates_nothing_new():
    conn, app, _ports = _block_fixture()
    _connect_blocks(conn, _MO, _MI)

    result = _connect_blocks(conn, _MO, _MI)

    assert result["links"] == []
    assert app.calls == 2
    assert len(app.links) == 2
    assert {(p["port"], p["already_connected"]) for p in result["unconnected_ports"]} >= {
        ("MO/Data Outport/StrucPort/BusA/Speed", True),
        ("MI/Data Inport/StrucPort/BusA/Speed", True),
    }


def test_connect_blocks_skips_inport_that_already_has_a_source():
    conn, _app, ports = _block_fixture()
    other = _DirectedPort("Elsewhere", _OUTPORT)
    ports.inp["Speed"].ConnectedObjects.append(other)

    result = _connect_blocks(conn, _MO, _MI)

    assert [link["source_port"] for link in result["links"]] == [
        "MO/Data Outport/StrucPort/BusB/Gear"
    ]
    assert {
        "side": "target",
        "port": "MI/Data Inport/StrucPort/BusA/Speed",
        "already_connected": True,
    } in result["unconnected_ports"]
    assert ports.inp["Speed"].ConnectedObjects == [other]


def test_connect_port_groups_only_pairs_ports_inside_the_groups():
    conn, _app, _ports = _block_fixture()

    result = _connect_blocks(
        conn,
        ("MO", "Data Outport", "StrucPort/BusA", None),
        ("MI", "Data Inport", "StrucPort/BusA", None),
    )

    assert [link["port_name"] for link in result["links"]] == ["Speed"]
    assert result["source"]["full_path"] == "MO/Data Outport/StrucPort/BusA"
    assert [p["port"] for p in result["unconnected_ports"]] == [
        "MO/Data Outport/StrucPort/BusA/Rpm",
        "MI/Data Inport/StrucPort/BusA/Torque",
    ]


def test_connect_blocks_rejects_a_single_port_as_side():
    conn, app, _ports = _block_fixture()

    result = _connect_blocks(conn, ("MO", "Data Outport", "StrucPort/BusA/Speed", None), _MI)

    assert result["reason"] == "path_is_model_port"
    assert result["endpoint"] == "source"
    assert app.calls == 0


def test_connect_blocks_reports_unknown_group_path_with_available_groups():
    conn, app, _ports = _block_fixture()

    result = _connect_blocks(conn, _MO, ("MI", "Data Inport", "StrucPort/BusC", None))

    assert result["reason"] == "port_group_not_found"
    assert result["endpoint"] == "target"
    assert result["available_group_paths"] == ["StrucPort", "StrucPort/BusB", "StrucPort/BusA"]
    assert app.calls == 0


def test_connect_blocks_requires_direction_for_same_level_duplicates():
    conn, app, _ports = _block_fixture()

    result = _connect_blocks(conn, ("FMU", "FIR", "", None), _MI)

    assert result["reason"] == "ambiguous_same_level_port_blocks"
    assert result["candidates"] == [
        {"port_block_path": "FMU/FIR", "direction": "inport"},
        {"port_block_path": "FMU/FIR", "direction": "outport"},
    ]
    assert app.calls == 0


def test_connect_blocks_direction_selects_one_of_same_level_duplicates():
    conn, app, _ports = _block_fixture()

    result = _connect_blocks(conn, ("FMU", "FIR", "", "outport"), _MI)

    assert result["source"]["direction"] == "outport"
    assert [p["port"] for p in result["unconnected_ports"] if p["side"] == "source"] == [
        "FMU/FIR/Output"
    ]
    assert app.calls == 1


def test_connect_blocks_rejects_direction_without_matching_block():
    conn, app, _ports = _block_fixture()

    result = _connect_blocks(conn, ("MO", "Data Outport", "", "inport"), _MI)

    assert result["reason"] == "model_port_block_not_found"
    assert "no inport model port block" in result["detail"]
    assert app.calls == 0


def test_connect_blocks_keeps_links_when_second_conflict_export_fails(monkeypatch):
    conn, app, _ports = _block_fixture()
    calls = []

    def export_conflicts(_connection):
        calls.append(True)
        if len(calls) == 2:
            raise _ComError("Conflict export failed")
        return []

    monkeypatch.setattr(model_topology_com, "export_conflict_tree", export_conflicts)

    result = _connect_blocks(conn, _MO, _MI)

    assert len(result["links"]) == 2
    assert result["conflicts_read_error"] == "Conflict export failed"
    assert "new_conflicts" not in result
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("port_types", "expected"),
    [
        ((2, 2), "inport"),
        ((3, 3), "outport"),
        (("2",), "inport"),
        (("3",), "outport"),
        ((2, 3), None),
        (("In",), None),
    ],
)
def test_block_direction_reads_raw_port_type_property(port_types, expected):
    # PortType values: 2 = data inport, 3 = data outport; _block_direction reads them via
    # _read_model_port_properties.
    ports = [_DirectedPort(f"P{index}", value) for index, value in enumerate(port_types)]
    block = _TopologyNode("Block", _BLOCK_PROPS, [_TopologyNode("Group", _GROUP_PROPS, ports)])

    assert [
        model_topology_com._read_model_port_properties(port)["port_type"] for port in ports
    ] == list(port_types)
    assert model_topology_com._block_direction(block) == expected


def test_connect_blocks_reports_links_outside_the_two_sides():
    conn, app, ports = _block_fixture()
    outside = _DirectedPort("Rpm", _INPORT)
    outside_block = _TopologyNode("Data Inport", _BLOCK_PROPS, [outside])
    outside_model = _TopologyNode("MX", ["Name", "Source type"], [outside_block])
    outside.Parent, outside_block.Parent = outside_block, outside_model
    conn.model_topology._children.append(outside_model)
    connect_by_name = app.ConnectObjectsAutomatically

    def connect(first, second, connection_type):
        created = connect_by_name(first, second, connection_type)
        ports.out["Rpm"].ConnectedObjects.append(outside)
        outside.ConnectedObjects.append(ports.out["Rpm"])
        return [*created, SimpleNamespace(First=ports.out["Rpm"], Second=outside)]

    app.ConnectObjectsAutomatically = connect

    result = _connect_blocks(conn, _MO, _MI)

    assert len(result["links"]) == 2
    assert result["other_links"] == [
        {
            "first_port": "MO/Data Outport/StrucPort/BusA/Rpm",
            "second_port": "MX/Data Inport/Rpm",
            "port_names": ["Rpm"],
            "connected": True,
        }
    ]
    assert [p["port"] for p in result["unconnected_ports"]] == [
        "MI/Data Inport/StrucPort/BusA/Torque"
    ]


# ── Model port block → model port block connections (service layer) ────────────

_BLOCK_ARGS = (
    "demosmd_io",
    "Out1",
    "Bus",
    None,
    "EngineAndBodyECUs_64-bit",
    "In1",
    "Bus",
    None,
)


def _patch_block_result(monkeypatch, **changes):
    from tests._fake_bridge import dispatch_returns

    result = dispatch_returns()["connect_model_port_block_to_model_port_block"](*_BLOCK_ARGS)
    result.update(changes)

    async def dispatch_result(*_args, **_kwargs):
        return result

    monkeypatch.setattr(model_svc, "dispatch", dispatch_result)
    return result


def _width_conflict(port_name):
    return {
        "name": "Mismatching data width",
        "context": "Model port mapping",
        "effect": "Warning during build",
        "children": [
            {
                "name": f"Mapping line ({port_name} - {port_name})",
                "children": [{"name": port_name, "children": []}] * 2,
            }
        ],
    }


def test_connect_model_port_block_to_model_port_block(fake_bridge):
    payload = run_ok(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert payload["status"] == "compatible"
    assert payload["verified"] is True
    assert payload["link_count"] == 2
    assert payload["links"][0] == {
        "source_port": "demosmd_io/Out1/Bus/Speed",
        "target_port": "EngineAndBodyECUs_64-bit/In1/Bus/Speed",
        "warnings": [],
    }
    assert payload["unconnected_port_count"] == 2


def test_connect_blocks_service_attaches_warnings_per_link(fake_bridge, monkeypatch):
    _patch_block_result(monkeypatch, new_conflicts=[_width_conflict("Gear")])

    payload = run_ok(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert payload["status"] == "warning"
    assert payload["links"][0]["warnings"] == []
    assert payload["links"][1]["warnings"] == [
        {"message": "Model port mapping: Mismatching data width", "effect": "Warning during build"}
    ]
    assert "with 1 warning(s)" in payload["message"]


def test_connect_blocks_service_marks_warning_shared_by_same_named_links(fake_bridge, monkeypatch):
    result = _patch_block_result(monkeypatch, new_conflicts=[_width_conflict("Speed")])
    for link in result["links"]:
        link["port_name"] = "Speed"

    payload = run_ok(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert [link["warnings"][0]["ambiguous_attribution"] for link in payload["links"]] == [
        True,
        True,
    ]


def test_connect_blocks_service_reports_nothing_connected(fake_bridge, monkeypatch):
    _patch_block_result(monkeypatch, links=[])

    payload = run_ok(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert payload["status"] == "nothing_connected"
    assert payload["link_count"] == 0
    assert "No new links" in payload["message"]


def test_connect_blocks_service_reports_unknown_when_conflicts_unreadable(fake_bridge, monkeypatch):
    result = _patch_block_result(monkeypatch, conflicts_read_error="Conflict export failed")
    del result["new_conflicts"]

    payload = run_ok(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert payload["status"] == "unknown"
    assert payload["link_count"] == 2
    assert "Do not repeat the operation" in payload["note"]


def test_connect_blocks_service_reports_nothing_connected_when_conflicts_unreadable(
    fake_bridge, monkeypatch
):
    result = _patch_block_result(monkeypatch, links=[], conflicts_read_error="Export failed")
    del result["new_conflicts"]

    payload = run_ok(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert payload["status"] == "nothing_connected"
    assert "note" not in payload
    assert "No new links" in payload["message"]


def test_connect_blocks_service_reports_links_outside_the_two_sides(fake_bridge, monkeypatch):
    other_link = {
        "first_port": "demosmd_io/Out1/Bus/Rpm",
        "second_port": "OtherModel/In1/Rpm",
        "port_names": ["Rpm"],
        "connected": True,
    }
    _patch_block_result(
        monkeypatch, links=[], other_links=[other_link], new_conflicts=[_width_conflict("Rpm")]
    )

    payload = run_ok(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert payload["status"] == "warning"
    assert payload["link_count"] == 0
    assert payload["other_link_count"] == 1
    assert payload["other_links"] == [
        {
            "first_port": "demosmd_io/Out1/Bus/Rpm",
            "second_port": "OtherModel/In1/Rpm",
            "warnings": [
                {
                    "message": "Model port mapping: Mismatching data width",
                    "effect": "Warning during build",
                }
            ],
        }
    ]
    assert "1 link(s) outside them" in payload["message"]
    assert payload["verified"] is True


def test_connect_blocks_service_asks_for_direction_on_same_level_duplicates(
    fake_bridge, monkeypatch
):
    candidates = [
        {"port_block_path": "FMU/FIR", "direction": "inport"},
        {"port_block_path": "FMU/FIR", "direction": "outport"},
    ]

    async def dispatch_result(*_args, **_kwargs):
        return {
            "error": True,
            "reason": "ambiguous_same_level_port_blocks",
            "endpoint": "source",
            "candidates": candidates,
            "detail": "Model 'FMU' has 2 model port blocks named 'FIR' at 'FMU'.",
        }

    monkeypatch.setattr(model_svc, "dispatch", dispatch_result)

    payload = run_raw(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert payload["success"] is False
    assert payload["error_code"] == "AMBIGUOUS_TARGET"
    assert payload["candidates"] == candidates
    assert "source_port_block_direction" in payload["next_action"]


def test_connect_blocks_service_points_single_ports_to_port_tool(fake_bridge, monkeypatch):
    async def dispatch_result(*_args, **_kwargs):
        return {
            "error": True,
            "reason": "path_is_model_port",
            "endpoint": "target",
            "detail": "'MI/Data Inport/StrucPort/BusA/Speed' is a single model port.",
        }

    monkeypatch.setattr(model_svc, "dispatch", dispatch_result)

    payload = run_raw(model_svc.connect_model_port_block_to_model_port_block(*_BLOCK_ARGS))

    assert payload["success"] is False
    assert "connect_model_port_to_model_port" in payload["next_action"]
