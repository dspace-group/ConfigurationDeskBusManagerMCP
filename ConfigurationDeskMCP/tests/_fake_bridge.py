# -*- coding: utf-8 -*-
"""Shared deterministic fake COM bridge for domain service tests.

The per-domain tool tests exercise the real service orchestration code with an
in-memory fake at the bridge boundary (``get_connection`` / ``dispatch`` /
``ensure_connected``). ``dispatch`` routes by the COM domain function's name to
a success-shaped return value, so only the COM call itself is simulated.

This keeps tests deterministic and reproducible without a real, installed
ConfigurationDesk.
"""

from __future__ import annotations

import importlib
import os
from types import SimpleNamespace
from typing import Any

# Every service module whose bridge boundary must be faked. Keep this in sync
# with the modules under ``sources.services`` that call ``dispatch``.
SERVICE_MODULES: tuple[str, ...] = (
    "sources.services.application_service",
    "sources.services.app_management_service",
    "sources.services.project_service",
    "sources.services.matrix_service",
    "sources.services.bus_config_service",
    "sources.services.model_topology_service",
    "sources.services.hardware_service",
    "sources.services.bus_access_service",
    "sources.services.io_functions_service",
    "sources.services.build_service",
    "sources.services.working_view_service",
    "sources.services.conflicts_service",
    "sources.services.configuration_service",
    "sources.services._workflow_readiness",
    "sources.services._observations",
)

# COM operations that were intentionally removed; dispatching them is a bug.
REMOVED_OPERATIONS = frozenset(
    {
        "connect_function_ports_to_model_ports",
        "connect_io_function_blocks_to_model_ports",
    }
)


def _model_name(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]


def _connect_model_port_to_model_port(
    source_model, source_block, source_path, target_model, target_block, target_path
):
    """Refuse port paths named 'refused'; same-model links get the UI warning conflict."""

    def endpoint(model, block, path):
        name = path.split("/")[-1]
        return {
            "model_name": model,
            "port_block_path": f"{model}/{block}",
            "port_path": path,
            "port_name": name,
            "full_path": f"{model}/{block}/{path}",
        }

    source = endpoint(source_model, source_block, source_path)
    target = endpoint(target_model, target_block, target_path)
    if "refused" in (source_path, target_path):
        return {
            "error": True,
            "reason": "connect_refused",
            "configurationdesk_message": "ConnectObjects\r\nConnectObjects: Cannot connect \r\n; HResult; ",
            "source": source,
            "target": target,
            "detail": "ConfigurationDesk refused to connect.",
        }
    conflicts = []
    if source_model == target_model:
        conflicts.append(
            {
                "context_set": "Model",
                "name": "Invalid connection between data port blocks of same model",
                "context": "Model port mapping",
                "property": "",
                "value": "",
                "effect": "Generate no code",
                "children": [
                    {
                        "name": f"Mapping line ({source['port_name']} - {target['port_name']})",
                        "context": "",
                        "property": "",
                        "value": "",
                        "effect": "",
                        "children": [
                            {"name": source["port_name"], "children": []},
                            {"name": target["port_name"], "children": []},
                        ],
                    }
                ],
            }
        )
    return {
        "source": source,
        "target": target,
        "connected": True,
        "new_conflicts": conflicts,
        "blocks_added_to_signal_chain": [],
    }


def _connect_model_port_block_to_model_port_block(
    source_model,
    source_block,
    source_group,
    source_direction,
    target_model,
    target_block,
    target_group,
    target_direction,
):
    """Two name-matched links between 'Bus' groups and one unconnected port per side."""

    def endpoint(model, block, group, direction):
        full = f"{model}/{block}/{group}" if group else f"{model}/{block}"
        return {
            "model_name": model,
            "port_block_path": f"{model}/{block}",
            "group_path": group,
            "direction": direction,
            "full_path": full,
        }

    source = endpoint(source_model, source_block, source_group, source_direction or "outport")
    target = endpoint(target_model, target_block, target_group, target_direction or "inport")
    links = [
        {
            "source_port": f"{source['full_path']}/{name}",
            "target_port": f"{target['full_path']}/{name}",
            "port_name": name,
            "connected": True,
        }
        for name in ("Speed", "Gear")
    ]
    return {
        "source": source,
        "target": target,
        "links": links,
        "other_links": [],
        "unconnected_ports": [
            {"side": "source", "port": f"{source['full_path']}/Rpm", "already_connected": False},
            {"side": "target", "port": f"{target['full_path']}/Torque", "already_connected": True},
        ],
        "blocks_added_to_signal_chain": [],
        "new_conflicts": [],
    }


def dispatch_returns() -> dict[str, Any]:
    """Map every COM domain function name → success-shaped return value.

    Values are either a static result or a callable receiving the domain
    function's real arguments (the leading connection argument excluded).
    """

    def _assign_ecu(
        bus_config_name=None, ecu_names=None, ecu_xpath=None, exclude_list="", part=None
    ):
        assert part in (None, "all", "simulated", "inspection", "manipulation")
        return {
            "status": "verified",
            "ecus": ecu_names or ["CentralGatewayEcu"],
            "parts": [part] if part else [],
        }

    def _assign_matrix(
        bus_config_name, element_name=None, element_type=None, matrix_xpath=None, part=None
    ):
        assert isinstance(bus_config_name, str) and bus_config_name
        assert part in (None, "all", "simulated", "inspection", "manipulation")
        assigned = [element_name] if element_name else ["CanBodyCluster"]
        return {"verified": True, "assigned": assigned, "parts": [part] if part else []}

    def _replace_matrix_assignment(
        bus_config_name,
        new_matrix_name,
        assigned_matrix_name=None,
        use_additional_replacing_conditions=None,
    ):
        assert isinstance(bus_config_name, str) and bus_config_name
        assert isinstance(new_matrix_name, str) and new_matrix_name
        node = assigned_matrix_name or "BusManagerComMatrix"
        source = {
            "File name": f"{new_matrix_name}.arxml",
            "File path": "mock-matrices",
            "Content hash": f"hash-{new_matrix_name}",
        }
        return {
            "bus_config_name": bus_config_name,
            "replaced_matrix_node": node,
            "new_matrix": new_matrix_name,
            "assigned_matrices_before": [node],
            "assigned_matrices_after": [node],
            "expected_source": source,
            "assigned_sources_before": [{"File name": f"{node}.arxml"}],
            "assigned_sources_after": [source],
            "deprecated_nodes": [],
            "additional_replacing_conditions": {
                "requested": use_additional_replacing_conditions,
                "previous": None if use_additional_replacing_conditions is None else False,
                "restored": None if use_additional_replacing_conditions is None else True,
            },
        }

    def _create_preconfigured_application_process(model_name, *args):
        assert isinstance(model_name, str) and model_name, (
            "create_preconfigured_application_process expects a non-empty model name"
        )
        return {"verified": True, "created_processes": ["AppProcess"], "model_name": model_name}

    def _create_application_process(
        name=None,
        bus_config_names=None,
        provide_default_task=True,
        processing_unit_application_name=None,
    ):
        process_name = name or "AppProcess"
        return {
            "verified": True,
            "process_name": process_name,
            "processing_unit_application": processing_unit_application_name
            or "ProcessingUnitApplication",
            "provide_default_task": provide_default_task,
            "default_task_set": bool(provide_default_task),
            "default_task_property": "ProvideDefaultTask" if provide_default_task else "",
            "default_task_name": "Periodic Task 1" if provide_default_task else None,
            "created_processes": [process_name],
        }

    def _add_models(models, application_process_mode=0, shared_process_name=None):
        assert models and all(isinstance(path, str) and isinstance(a, bool) for path, a in models)
        added = [_model_name(path) for path, _ in models]
        if application_process_mode == 0:
            created = list(added)
            assignments = {name: [name] for name in added}
        elif application_process_mode == 1:
            created = [shared_process_name or "ApplicationProcess_1"]
            assignments = {name: list(created) for name in added}
        else:
            created = []
            assignments = {name: [] for name in added}
        return {
            "added": added,
            "verified": True,
            "all_models": sorted(added),
            "created_processes": created,
            "assignments": assignments,
            "rename_detail": "",
        }

    def _add_models_to_application_process(models, application_process_name, optimize=True):
        added = [_model_name(path) for path, _ in models]
        return {
            "application_process": application_process_name,
            "added": added,
            "failed": [],
            "verified": True,
            "all_models": sorted(added),
            "assignments": {name: [application_process_name] for name in added},
            "optimized": bool(optimize),
            "optimize_detail": "",
        }

    def _create_preconfigured_application_processes(model_names, processing_unit_application):
        return {
            "verified": True,
            "processing_unit_application": processing_unit_application,
            "created_processes": list(model_names),
            "assignments": {name: [name] for name in model_names},
        }

    return {
        # ── application_com / connection ──────────────────────────────────
        "disconnect": True,
        "get_status": {
            "connected": True,
            "project": "DemoProject",
            "project_name": "DemoProject",
            "application": "App",
            "application_name": "App",
        },
        "save_project": {"saved": True, "verified": True},
        "undo": {},
        "redo": {},
        # ── app_management_com ────────────────────────────────────────────
        "add_application": lambda name, *a: {"verified": True, "name": name},
        "activate_application": {"verified": True},
        "remove_application": {"verified": True},
        "list_applications": {"applications": ["App"], "active": "App"},
        # ── project_com ───────────────────────────────────────────────────
        "create_project": lambda *a: {"verified": True, "detail": "created"},
        "open_project": {"verified": True, "detail": "opened"},
        "close_project": {"verified": True},
        "remove_project": {"verified": True},
        "set_project_root": {"verified": True, "detail": "root set"},
        "list_projects": ["DemoProject"],
        "get_project_path": "D:/Projects/Demo",
        "backup_project": lambda path, *a: {"verified": True, "path": path},
        "open_project_from_backup": lambda backup_path, *a: {"verified": True, "path": backup_path},
        # ── matrix_com ────────────────────────────────────────────────────
        "add_communication_matrix": lambda path, *a: {
            "verified": True,
            "path": path,
            "new_clusters": [
                "CanBodyCluster",
                "CanPowertrainCluster",
                "LinDoorCluster",
                "LinSeatCluster",
            ],
            "new_ecus": ["CentralGatewayEcu"],
        },
        "remove_communication_matrix": {"verified": True, "removed": ["CanBodyCluster"]},
        "_execute_matrix_replacement": _replace_matrix_assignment,
        "list_matrices": {
            "matrices": {
                "clusters": [
                    "CanBodyCluster",
                    "CanPowertrainCluster",
                    "LinDoorCluster",
                    "LinSeatCluster",
                ],
                "ecus": ["CentralGatewayEcu"],
            }
        },
        "find_matrix_elements": {
            "elements": [{"name": "EngineSpeed"}],
            "count": 1,
            "xpath_used": "//BusISignal",
        },
        "set_matrix_element_property": {
            "set_count": 1,
            "verified_count": 1,
            "mismatch_count": 0,
            "elements": ["matrix_element"],
            "property_name": "Length",
            "relation": "CommunicationMatricesByClusters",
        },
        # ── bus_config_com ────────────────────────────────────────────────
        "create": lambda name=None, *a: {"verified": True, "name": name or "BusConfiguration1"},
        "remove": {"verified": True, "removed": ["BusConfiguration1"]},
        "list_configs": ["RestbusBusConfig"],
        "find_elements": {"elements": [{"name": "FunctionPort1"}], "count": 1},
        "assign_ecu": _assign_ecu,
        "assign_matrix": _assign_matrix,
        "add_feature": {"verified": True, "elements": ["feature_element"]},
        "remove_elements": {"verified": True, "removed": ["feature_element"]},
        "generate_containers": {},
        "set_function_port_property": {"set_count": 1, "verified_count": 1, "mismatch_count": 0},
        "set_bus_config_element_property": {
            "set_count": 1,
            "verified_count": 1,
            "mismatch_count": 0,
            "elements": ["feature_element"],
            "property_name": "Countdown start value",
        },
        "assign_to_application_process": {"verified": True, "process": "AppProcess"},
        # ── model_topology_com ────────────────────────────────────────────
        "add_models": _add_models,
        "add_models_to_application_process": _add_models_to_application_process,
        "create_preconfigured_application_processes": _create_preconfigured_application_processes,
        "replace_model": {"replaced_path": "demo.sic"},
        "remove_model": {"verified": True},
        "analyze_models": {},
        "create_application_process": _create_application_process,
        "optimize_application_processes": lambda names: {"optimized": list(names)},
        "list_processing_unit_application_names": ["ProcessingUnitApplication"],
        "list_models": [
            "CentralGatewayECU_64-bit",
            "EngineAndBodyECUs_64-bit",
            "demosmd_io",
        ],
        "list_model_connections": [],
        "add_model_to_signal_chain": {"port_blocks_added": 2},
        "add_model_port_block_to_signal_chain": {
            "port_block_name": "In1",
            "port_block_path": "demosmd_io/In1",
            "port_blocks_added": 1,
        },
        "list_model_port_blocks": [
            {"name": "In1", "path": "demosmd_io/In1", "identifier": "In1"},
            {"name": "Out1", "path": "demosmd_io/Out1", "identifier": "Out1"},
        ],
        "list_model_ports": lambda model_name=None, port_block_name=None: (
            {
                "error": True,
                "reason": "model_port_block_not_found",
                "available_port_blocks": ["demosmd_io/In1", "demosmd_io/Out1"],
                "detail": (
                    f"Model '{model_name}' does not expose a model port block named "
                    f"'{port_block_name}'."
                ),
            }
            if port_block_name and port_block_name not in ("In1", "Out1")
            else {
                "model_name": model_name,
                "port_blocks_scanned": [port_block_name] if port_block_name else ["In1", "Out1"],
                "ports": [
                    {
                        "name": "In1",
                        "port_block_name": "In1",
                        "port_type": 2,
                        "data_type": "Float64",
                        "data_width": 1,
                    },
                    {
                        "name": "Out1",
                        "port_block_name": "Out1",
                        "port_type": 3,
                        "data_type": "Float64",
                        "data_width": 1,
                    },
                ],
                "count": 2,
                "leaf_ports": [
                    {
                        "name": "In1",
                        "port_path": "In1",
                        "port_block_name": "In1",
                        "port_block_path": "demosmd_io/In1",
                        "full_path": "demosmd_io/In1/In1",
                        "port_type": 2,
                    },
                    {
                        "name": "Speed",
                        "port_path": "Bus/Speed",
                        "port_block_name": "Out1",
                        "port_block_path": "demosmd_io/Out1",
                        "full_path": "demosmd_io/Out1/Bus/Speed",
                        "port_type": 3,
                    },
                    {
                        "name": "Gear",
                        "port_path": "Bus/Gear",
                        "port_block_name": "Out1",
                        "port_block_path": "demosmd_io/Out1",
                        "full_path": "demosmd_io/Out1/Bus/Gear",
                        "port_type": 3,
                    },
                ],
            }
        ),
        "connect_model_port_to_model_port": _connect_model_port_to_model_port,
        "connect_model_port_block_to_model_port_block": _connect_model_port_block_to_model_port_block,
        "list_application_process_names": ["AppProcess"],
        # ── hardware_com ──────────────────────────────────────────────────
        "add_hardware_platform": {
            "platform_name": "SCALEXIO_1",
            "hardware_items": ["SCALEXIO_Rack"],
            "verified": True,
        },
        "add_hardware_element": lambda etype=None, *a: {
            "element_name": etype or "Element",
            "hardware_items": [etype or "Element"],
            "verified": True,
        },
        "add_processing_unit_application": {
            "processing_unit_application_created": True,
            "processing_unit_application_detail": "created",
        },
        "import_hardware_topology": {"verified": True, "hardware_items": ["SCALEXIO_Rack"]},
        "scan_hardware": {"verified": True, "hardware_items": ["SCALEXIO_Rack"]},
        "remove_hardware": {"verified": True},
        "refresh_platforms": {"platforms": ["SCALEXIO_1"]},
        "list_hardware_names": ["SCALEXIO_Rack"],
        "list_platforms": ["SCALEXIO_1"],
        # ── bus_access_com ────────────────────────────────────────────────
        "create_bus_function_block": {"verified": True, "properties": {}},
        "set_bus_function_block_property": {
            "verified": True,
            "value_set": "500000",
            "value_readback": "500000",
        },
        "list_bus_function_block_properties": {"properties": [], "count": 0},
        "list_bus_access_requests": {"requests": [f"req{i}" for i in range(8)], "count": 8},
        "assign_bus_access": {"verified": True, "assigned_configs": ["cfg"], "verified_count": 1},
        "list_assignable_channel_sets": {"channel_sets": ["ch0"], "count": 1},
        "assign_channel_set": {"channel_set": "ch0"},
        "auto_assign_channel_set": {},
        "assign_hardware_automatically": {
            "verified": True,
            "assigned_function_blocks": ["VoltageOut_FB", "VoltageIn_FB"],
        },
        "create_preconfigured_application_process": _create_preconfigured_application_process,
        "auto_connect_function_blocks_to_model_port_blocks": {
            "verified": True,
            "function_blocks": ["CAN_Restbus"],
            "links_before": 0,
            "links_after": 1,
            "new_links": 1,
        },
        # ── io_functions_com ──────────────────────────────────────────────
        "add_io_function_block": {"verified": True, "properties": {}},
        "list_io_function_block_types": {
            "types": ["Voltage Out", "Voltage In", "PWM Out", "Digital In"],
            "count": 4,
        },
        "connect_function_block_port_to_model_port": {"verified": True},
        # ── configuration_com ─────────────────────────────────────────────
        "list_configuration": [
            {"name": "App", "depth": 0, "roles": ["Application"]},
            {"name": "Periodic Task 1", "depth": 1, "roles": ["Task"]},
        ],
        # ── working_view_com ──────────────────────────────────────────────
        "check_conflicts": {"conflicts": [], "count": 0},
        "list_working_views": ["DefaultView"],
        "create_working_view": {"verified": True},
        "remove_working_view": {"removed": True, "verified": True},
        "clear_all_working_views": {"verified": True},
        "export_working_view": lambda name, path, *a: {"verified": True, "path": path},
        # ── conflicts_com ─────────────────────────────────────────────────
        "read_conflicts_snapshot": {
            "creation_time_utc": "2026-12-03T07:50:00+00:00",
            "conflicts": [],
        },
        # ── build_com ─────────────────────────────────────────────────────
        "build_application": {
            "success": True,
            "result_folder": "D:/out",
            "rta_path": "D:/out/app.rta",
        },
        "get_build_result": "D:/out/app.rta",
    }


class FakeConnection(SimpleNamespace):
    """In-memory stand-in for the COM connection object."""

    is_connected = True
    state = SimpleNamespace(value="CONNECTED")

    def disconnect(self, save: bool = True) -> bool:  # pragma: no cover - faked via dispatch
        return True

    def health_check(self) -> bool:
        return True


def install(monkeypatch) -> FakeConnection:
    """Patch the bridge boundary in every service module with an in-memory fake."""
    returns = dispatch_returns()
    connection = FakeConnection()

    async def fake_dispatch(fn, *args, **kwargs):
        name = getattr(fn, "__name__", "")
        if name in REMOVED_OPERATIONS:
            raise AssertionError(f"Removed operation was dispatched: {name}")
        if name == "_inspect_connection":
            return {"connection_state": "CONNECTED", "health_check": True}
        if name not in returns:
            raise AssertionError(f"Unexpected dispatch target: {name}")
        handler = returns[name]
        if callable(handler):
            # Drop the leading connection argument before forwarding.
            return handler(*args[1:])
        return handler

    async def fake_ensure_connected(*args, **kwargs):
        return False

    for mod_name in SERVICE_MODULES:
        module = importlib.import_module(mod_name)
        monkeypatch.setattr(module, "dispatch", fake_dispatch, raising=False)
        monkeypatch.setattr(module, "get_connection", lambda: connection, raising=False)
        if hasattr(module, "ensure_connected"):
            monkeypatch.setattr(module, "ensure_connected", fake_ensure_connected, raising=False)

    return connection
