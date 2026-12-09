"""COM wrappers for ConfigurationDesk model topology operations.

All functions must be called on the STA thread via dispatch().
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from configurationdesk_com_bridge.domains._conflict_export import (
    export_conflict_tree,
    new_conflicts,
)
from configurationdesk_com_bridge.domains._model_hierarchy import (
    PATH_SEPARATOR,
    ModelPortBlockRef,
    ambiguous_hierarchy_error,
    block_identifier,
    collect_model_port_blocks,
    distinct_parent_paths,
    distinct_paths,
    find_node,
    find_port,
    is_model_port,
    iter_leaf_ports,
    iter_port_groups,
    match_model_port_blocks,
    names_at_multiple_levels,
    normalize_block_path,
)
from configurationdesk_com_bridge.domains._property_helpers import (
    iter_properties,
    normalize_property_name,
)
from configurationdesk_com_bridge.domains.verify_com import (
    _iter_com_items,
    list_application_process_names,
    list_model_names,
    wait_for_state,
)

_log = logging.getLogger(__name__)

# ``ApplicationProcessToModel`` enumeration used by the ModelTopology ``AddModels`` operation.
AP_ONE_FOR_EACH = 0
AP_ONE_FOR_ALL = 1
AP_NONE = 2

_IMPLEMENTATION_ROLE = "ImplementationPackage"


def _com_array(items: list[Any]):
    import pythoncom  # noqa: PLC0415
    import win32com.client  # noqa: PLC0415

    return win32com.client.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_VARIANT, list(items))


def _iter_application_processes(atm_relation):
    try:
        top_nodes = list(atm_relation.GetTopNodes())
    except Exception:
        return
    for top in top_nodes:
        for element in _iter_relation_descendants(atm_relation, top):
            try:
                roles = list(element.Roles)
            except Exception:
                continue
            if "ApplicationProcess" in roles:
                yield element


def _find_application_process(connection, name: str):
    try:
        atm_relation = connection.relations.Item("ApplicationConfiguration")
    except Exception:
        return None
    for process in _iter_application_processes(atm_relation):
        if _element_name(process) == name:
            return process
    return None


def list_model_assignments(connection) -> dict[str, list[str]]:
    """Map every application process name to the model implementations assigned to it."""
    try:
        atm_relation = connection.relations.Item("ApplicationConfiguration")
    except Exception:
        return {}
    assignments: dict[str, list[str]] = {}
    for process in _iter_application_processes(atm_relation):
        models: list[str] = []
        try:
            children = list(atm_relation.GetElements(process))
        except Exception:
            children = []
        for child in children:
            try:
                roles = list(child.Roles)
            except Exception:
                continue
            if _IMPLEMENTATION_ROLE in roles:
                models.append(_element_name(child))
        assignments[_element_name(process)] = models
    return assignments


def _models_to_processes(connection, model_names: list[str]) -> dict[str, list[str]]:
    wanted = set(model_names)
    result: dict[str, list[str]] = {name: [] for name in model_names}
    for process, models in list_model_assignments(connection).items():
        for model in models:
            if model in wanted:
                result[model].append(process)
    return result


def _wait_for_added_models(connection, before: list[str], expected: int):
    before_set = set(before)
    verified, current = wait_for_state(
        lambda: list_model_names(connection),
        lambda names: len(set(names) - before_set) >= expected,
        timeout_s=120.0,
    )
    added = [name for name in current if name not in before_set]
    return verified, added, current


def add_models(
    connection,
    models: list[tuple[str, bool]],
    application_process_mode: int = AP_ONE_FOR_EACH,
    shared_process_name: Optional[str] = None,
) -> dict[str, Any]:
    """Add model files in one ``AddModels`` call.

    *models* holds ``(absolute_path, analyze_complete)`` pairs.
    *application_process_mode* is an ``ApplicationProcessToModel`` value. With
    ``AP_ONE_FOR_ALL`` the created application process is renamed to
    *shared_process_name* when given.
    """
    mt = connection.model_topology
    before_models = list_model_names(connection)
    before_processes = set(list_application_process_names(connection))

    descriptions = []
    for path, analyze in models:
        description = mt.Configure("CreateModelDescription", [])
        description.FilePath = path
        description.AnalyzeComplete = bool(analyze)
        descriptions.append(description)
    mt.Configure("AddModels", [application_process_mode, *descriptions])

    verified, added, all_models = _wait_for_added_models(connection, before_models, len(models))
    if application_process_mode != AP_NONE:
        wait_for_state(
            lambda: list_application_process_names(connection),
            lambda names: bool(set(names) - before_processes),
            timeout_s=30.0,
        )
    created = [
        name for name in list_application_process_names(connection) if name not in before_processes
    ]

    rename_detail = ""
    if application_process_mode == AP_ONE_FOR_ALL and shared_process_name and len(created) == 1:
        process = _find_application_process(connection, created[0])
        try:
            process.Name = shared_process_name
            created = [_element_name(process) or shared_process_name]
        except Exception as exc:
            rename_detail = f"Could not rename '{created[0]}' to '{shared_process_name}': {exc}"

    return {
        "added": added,
        "verified": verified,
        "all_models": sorted(all_models),
        "created_processes": created,
        "assignments": _models_to_processes(connection, added),
        "rename_detail": rename_detail,
    }


def add_models_to_application_process(
    connection,
    models: list[tuple[str, bool]],
    application_process_name: str,
    optimize: bool = True,
) -> dict[str, Any]:
    """Add model files one by one to an existing application process.

    Uses the ``AddModel`` operation with the application process as fifth
    parameter. A failing model does not stop the remaining ones. With
    *optimize*, ``Algorithms.OptimizeConfiguration`` is run on the application
    process afterwards so the new runnable functions are assigned to tasks.
    """
    mt = connection.model_topology
    before_models = list_model_names(connection)
    failed: list[dict[str, str]] = []
    issued = 0
    for path, analyze in models:
        try:
            mt.Configure("AddModel", [path, bool(analyze), "", False, application_process_name])
            issued += 1
        except Exception as exc:
            failed.append({"path": path, "detail": str(exc)})

    verified, added, all_models = (
        _wait_for_added_models(connection, before_models, issued)
        if issued
        else (False, [], before_models)
    )

    optimized = False
    optimize_detail = ""
    if optimize and added:
        process = _find_application_process(connection, application_process_name)
        if process is None:
            optimize_detail = f"Application process '{application_process_name}' not found."
        else:
            try:
                connection.algorithms.OptimizeConfiguration(_com_array([process]))
                optimized = True
            except Exception as exc:
                optimize_detail = f"OptimizeConfiguration failed: {exc}"

    return {
        "application_process": application_process_name,
        "added": added,
        "failed": failed,
        "verified": verified and not failed,
        "all_models": sorted(all_models),
        "assignments": _models_to_processes(connection, added),
        "optimized": optimized,
        "optimize_detail": optimize_detail,
    }


def optimize_application_processes(
    connection, application_process_names: list[str]
) -> dict[str, Any]:
    """Run ``Algorithms.OptimizeConfiguration`` on the named application processes in one call.

    ConfigurationDesk rejects the whole call when any entity is invalid, so every
    name is resolved before the command is issued.
    """
    try:
        atm_relation = connection.relations.Item("ApplicationConfiguration")
    except Exception as exc:
        return {"error": True, "detail": f"ApplicationConfiguration relation not available: {exc}"}
    processes = {
        _element_name(process): process for process in _iter_application_processes(atm_relation)
    }
    missing = [name for name in application_process_names if name not in processes]
    if missing:
        return {
            "error": True,
            "detail": (
                f"Application process(es) not found: {', '.join(missing)}. "
                f"Available: {', '.join(sorted(processes)) or '(none)'}."
            ),
        }
    connection.algorithms.OptimizeConfiguration(
        _com_array([processes[name] for name in application_process_names])
    )
    return {"optimized": list(application_process_names)}


def create_preconfigured_application_processes(
    connection, model_names: list[str], processing_unit_application_name: str
) -> dict[str, Any]:
    """Create one preconfigured application process per model on a given processing unit application.

    Uses ``Algorithms.CreatePreConfiguredApplicationProcessAutomatically`` with
    the processing unit application as parent.
    """
    try:
        atm_relation = connection.relations.Item("ApplicationConfiguration")
    except Exception as exc:
        return {"error": True, "detail": f"ApplicationConfiguration relation not available: {exc}"}
    pua, detail = _resolve_processing_unit_application(
        connection, atm_relation, processing_unit_application_name
    )
    if pua is None:
        return {"error": True, "detail": detail}

    wanted = set(model_names)
    model_objects = []
    for model in _iter_com_items(connection.model_topology):
        try:
            if model.Name in wanted:
                model_objects.append(model)
        except Exception:
            continue
    if len(model_objects) != len(wanted):
        found = {_element_name(model) for model in model_objects}
        return {
            "error": True,
            "detail": f"Models not found in the model topology: {sorted(wanted - found)}.",
        }

    before_processes = set(list_application_process_names(connection))
    connection.algorithms.CreatePreConfiguredApplicationProcessAutomatically(
        _com_array(model_objects), pua
    )
    verified, processes_after = wait_for_state(
        lambda: list_application_process_names(connection),
        lambda names: len(set(names) - before_processes) >= len(model_objects),
        timeout_s=120.0,
    )
    return {
        "verified": verified,
        "processing_unit_application": _element_name(pua),
        "created_processes": [name for name in processes_after if name not in before_processes],
        "assignments": _models_to_processes(connection, model_names),
    }


def replace_model(
    connection, path: str, model_name: Optional[str] = None, analyze: bool = True
) -> dict[str, Any]:
    """Replace model(s) with a new model file."""
    abs_path = os.path.abspath(path)
    mt = connection.model_topology
    if model_name:
        mt.Configure("ReplaceModel", [abs_path, analyze, "", model_name])
    else:
        if abs_path.endswith((".sic", ".bsc", ".fmu")):
            mt.Configure("Replace", [6, "ModelTopology", abs_path, False])
        else:
            mt.Configure("Replace", [abs_path, analyze, ""])
    return {"path": abs_path, "model_name": model_name}


def remove_model(connection, name: str) -> dict[str, Any]:
    """Remove a model from the project."""
    connection.model_topology.Configure("RemoveModel", [name])
    remaining = list_model_names(connection)
    verified = name not in remaining
    return {"name": name, "verified": verified, "remaining": remaining}


def analyze_models(connection) -> dict[str, Any]:
    """Analyze all models for ports and interfaces."""
    connection.model_topology.Configure("AnalyzeComplete", [])
    return {"issued": True}


def _create_data_object(rel, parent, type_name: str):
    """Create a child DataObject of ``type_name`` under ``parent`` via *rel*.

    Preferred path is via the relation's ``GetCreatableTypes`` and ``CreateDataObject`` methods:
        creatable = relation.GetCreatableTypes(parent)
        relation.CreateDataObject(creatable.Item(<TypeName>), parent)

    Falls back to ``parent.CreateChild(parent.DataObjectTypes.Item(<TypeName>))``
    when the relation does not expose ``GetCreatableTypes``/``CreateDataObject``
    or the named type is not found there. Returns the created object or
    ``None`` if both paths fail.
    """
    # Preferred relation-based path.
    try:
        creatable = rel.GetCreatableTypes(parent)
    except Exception:
        creatable = None

    if creatable is not None:
        target_type = None
        try:
            for idx in range(1, creatable.Count + 1):
                cand = creatable.Item(idx)
                try:
                    if cand.Name == type_name:
                        target_type = cand
                        break
                except Exception:
                    continue
        except Exception:
            target_type = None
        if target_type is not None:
            try:
                return rel.CreateDataObject(target_type, parent)
            except Exception as exc:
                _log.debug("CreateDataObject(%s) failed: %s", type_name, exc)

    # Fallback: CreateChild via the parent's DataObjectTypes collection.
    try:
        type_obj = parent.DataObjectTypes.Item(type_name)
    except Exception:
        return None
    try:
        return parent.CreateChild(type_obj)
    except Exception as exc:
        _log.debug("CreateChild(%s) failed: %s", type_name, exc)
        return None


def _iter_relation_descendants(rel, parent):
    try:
        children = rel.GetElements(parent)
    except Exception:
        return []

    collected = []
    for child in children:
        collected.append(child)
        collected.extend(_iter_relation_descendants(rel, child))
    return collected


def _find_processing_unit_applications(atm_relation) -> tuple[list[Any], str]:
    """Return all ProcessingUnitApplications of the executable application.

    Returns ``(puas, error_detail)``. ``error_detail`` is non-empty only when
    the ApplicationConfiguration relation could not be read.
    """
    try:
        top_nodes = atm_relation.GetTopNodes()
    except Exception as exc:
        return [], f"Cannot read ApplicationConfiguration top nodes: {exc}"
    try:
        if top_nodes.Count == 0:
            return [], "ApplicationConfiguration has no top-level executable application."
        exec_app = top_nodes.Item(0)
    except Exception as exc:
        return [], f"Cannot access executable application: {exc}"

    try:
        descendants = _iter_relation_descendants(atm_relation, exec_app)
    except Exception as exc:
        return [], f"Cannot enumerate ApplicationConfiguration descendants: {exc}"

    puas = []
    for el in descendants:
        try:
            roles = list(el.Roles)
        except Exception:
            roles = []
        if "ProcessingUnitApplication" in roles:
            puas.append(el)
    return puas, ""


def _element_name(element) -> str:
    try:
        return element.Name
    except Exception:
        return ""


def list_processing_unit_application_names(connection) -> list[str]:
    """Return the names of all ProcessingUnitApplications of the executable application."""
    try:
        atm_relation = connection.relations.Item("ApplicationConfiguration")
    except Exception:
        return []
    puas, _ = _find_processing_unit_applications(atm_relation)
    return [_element_name(pua) for pua in puas]


def _resolve_processing_unit_application(
    connection, atm_relation, processing_unit_application_name: Optional[str] = None
):
    """Locate the target ProcessingUnitApplication under the executable application.

    With ``processing_unit_application_name`` the processing unit application
    of that name is returned (exact match first, then case-insensitive).
    Without a name, the executable application must contain exactly one
    processing unit application.

    Returns ``(pua, error_detail)``. When no processing unit application can be
    resolved, ``pua`` is ``None`` and ``error_detail`` describes the cause.
    """
    puas, detail = _find_processing_unit_applications(atm_relation)
    if detail:
        return None, detail

    if not puas:
        return None, (
            "No ProcessingUnitApplication is available under the executable application. "
            "ConfigurationDesk treats hardware topology and processing-unit applications as separate "
            "configuration objects; register/import hardware for processing-unit assignment, then add a "
            "ProcessingUnitApplication explicitly before creating an application process."
        )

    available = [_element_name(pua) for pua in puas]
    if processing_unit_application_name:
        for pua, pua_name in zip(puas, available):
            if pua_name == processing_unit_application_name:
                return pua, ""
        wanted = processing_unit_application_name.lower()
        for pua, pua_name in zip(puas, available):
            if pua_name.lower() == wanted:
                return pua, ""
        return None, (
            f"ProcessingUnitApplication '{processing_unit_application_name}' not found. "
            f"Available processing unit applications: {', '.join(available)}."
        )

    if len(puas) > 1:
        return None, (
            "The executable application contains several processing unit applications "
            f"({', '.join(available)}); specify which one should host the application process."
        )
    return puas[0], ""


def _set_provide_default_task(process) -> tuple[bool, str]:
    """Set the ``ProvideDefaultTask`` property on an application process.

    Mirrors the UI checkbox *Provide default task* on the Application Process
    Properties pane. When set to ``True``, ConfigurationDesk automatically
    creates a periodic default task with a resolved runnable function on the
    application process (or converts an existing periodic task into the
    default task). This is the canonical, documented way to obtain an
    "application process providing default task" via the automation API.

    Returns ``(success, detail)``. The detail string identifies which
    property name was matched (the COM identifier is not always the same
    PascalCase string across releases, so we probe a few well-known
    spellings and finally enumerate ``Properties`` for any name that
    contains "DefaultTask").
    """
    candidates = ("ProvideDefaultTask", "ProvidesDefaultTask", "HasDefaultTask")
    for prop_name in candidates:
        try:
            prop = process.Properties.Item(prop_name)
        except Exception:
            continue
        try:
            if prop.TrySetValue(True):
                return True, prop_name
        except Exception:
            try:
                prop.Value = True
                return True, prop_name
            except Exception:
                continue

    # Fallback: enumerate properties and look for any with "DefaultTask" in
    # the name. This is defensive against COM identifier renames.
    try:
        for prop in process.Properties:
            try:
                pname = prop.Name
            except Exception:
                continue
            if "DefaultTask" not in pname:
                continue
            try:
                if prop.TrySetValue(True):
                    return True, pname
            except Exception:
                try:
                    prop.Value = True
                    return True, pname
                except Exception:
                    continue
    except Exception:
        pass
    return False, ""


def _find_default_task_name(process) -> Optional[str]:
    """Return the name of the (default) task on *process*, if any."""
    try:
        for child in process:
            try:
                roles = list(child.Roles)
            except Exception:
                roles = []
            if "Task" in roles or "DefaultTask" in roles:
                try:
                    return child.Name
                except Exception:
                    continue
        # Fallback: first child.
        try:
            if process.Count > 0:
                return process.Item(0).Name
        except Exception:
            pass
    except Exception:
        pass
    return None


def _assign_process_to_bus_configs(
    connection,
    process,
    process_name: Optional[str],
    bus_config_names: Optional[list[str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Assign the freshly created application process to bus configurations.

    * ``bus_config_names is None`` → assign to *all* existing bus configurations
      (so the freshly created application-process-with-default-task becomes
      immediately usable for bus simulation, mirroring the UX expectation).
    * ``bus_config_names == []`` → skip assignment.
    * Specific names → only those configurations are targeted; missing names
      are reported back.

    Returns ``(assignments, missing_names)``.
    """
    assignments: list[dict[str, Any]] = []
    missing: list[str] = []

    try:
        bc_props_rel = connection.relations.Item("BusConfigurationsWithProperties")
    except Exception as exc:
        assignments.append(
            {"error": True, "detail": f"BusConfigurationsWithProperties not available: {exc}"}
        )
        return assignments, missing

    try:
        top_bcs = list(bc_props_rel.GetTopNodes())
    except Exception as exc:
        assignments.append({"error": True, "detail": f"Cannot enumerate bus configurations: {exc}"})
        return assignments, missing

    bcs_by_name: dict[str, Any] = {}
    for node in top_bcs:
        try:
            bcs_by_name[node.Name] = node
        except Exception:
            continue

    if bus_config_names is None:
        # Assign to every existing bus configuration.
        targets = list(bcs_by_name.items())
    elif not bus_config_names:
        return assignments, missing
    else:
        targets = []
        for bc_name in bus_config_names:
            bc = bcs_by_name.get(bc_name)
            if bc is None:
                missing.append(bc_name)
                assignments.append(
                    {
                        "bus_config": bc_name,
                        "verified": False,
                        "error": True,
                        "detail": f"Bus configuration '{bc_name}' not found.",
                    }
                )
                continue
            targets.append((bc_name, bc))

    for bc_name, bc in targets:
        try:
            bc.Properties.Item("ManuallyAssignedApplicationProcess").Value = process
        except Exception as exc:
            assignments.append(
                {
                    "bus_config": bc_name,
                    "verified": False,
                    "error": True,
                    "detail": f"Assignment failed: {exc}",
                }
            )
            continue

        assigned_name: Optional[str] = None
        try:
            readback = bc.Properties.Item("ManuallyAssignedApplicationProcess").Value
            if readback is not None:
                assigned_name = readback.Name
        except Exception:
            assigned_name = None
        assignments.append(
            {
                "bus_config": bc_name,
                "verified": bool(assigned_name) and assigned_name == process_name,
                "assigned_process": assigned_name,
            }
        )

    return assignments, missing


def create_application_process(
    connection,
    name: Optional[str] = None,
    bus_config_names: Optional[list[str]] = None,
    provide_default_task: bool = True,
    processing_unit_application_name: Optional[str] = None,
) -> dict[str, Any]:
    """Create an application process, optionally providing a default task.

    With ``provide_default_task=True`` this mirrors the ConfigurationDesk UI
    command *New → Application Process (Providing Default Task)*:

      1. Create an ``ApplicationProcess`` on the target
         ``ProcessingUnitApplication`` of the executable application via the
         ``ApplicationConfiguration`` relation.
      2. Set the application process's ``ProvideDefaultTask`` property to
         ``True``. ConfigurationDesk then automatically creates a periodic
         default task with a resolved runnable function on the application
         process — exactly what the UI command produces.
      3. Optionally assign the freshly created application process to bus
         configurations (sets ``ManuallyAssignedApplicationProcess`` on each
         target bus configuration).

    With ``provide_default_task=False`` step 2 is skipped, which mirrors the
    plain *New → Application Process* command: the application process is created
    without a task, so tasks must be created manually, can be provided by model
    implementations, or can be created and configured automatically using the
    Optimize Configuration command for application processes with models.

    An application process providing a default task is the canonical way to set up
    scheduling when working *without* a behavior model (e.g. pure restbus
    simulation that is only accessed from experiment software). Use
    :func:`create_preconfigured_application_process` instead when an
    application process should be created for a specific behavior model.

    Parameters
    ----------
    name
        Optional human-readable name for the new application process. When
        omitted, the ConfigurationDesk default name is kept.
    provide_default_task
        ``True`` (default) → set ``ProvideDefaultTask`` so ConfigurationDesk
        creates the periodic default task. ``False`` → create a bare
        application process without touching the property.
    bus_config_names
        Controls bus configuration assignment of the new application process:

        * ``None`` (default) → assign to **every** existing bus configuration.
          This mirrors the expectation that an application-process-with-default-
          task should immediately drive the existing bus configurations.
        * Non-empty list → assign only to the named bus configurations.
          Unknown names are returned in ``missing_bus_configs``.
        * Empty list (``[]``) → skip bus configuration assignment entirely.
    processing_unit_application_name
        Name of the ProcessingUnitApplication that hosts the new application
        process.
    """
    try:
        atm_relation = connection.relations.Item("ApplicationConfiguration")
    except Exception as exc:
        return {"error": True, "detail": f"ApplicationConfiguration relation not available: {exc}"}

    pua, detail = _resolve_processing_unit_application(
        connection, atm_relation, processing_unit_application_name
    )
    if pua is None:
        return {"error": True, "detail": detail}
    pua_name = _element_name(pua) or processing_unit_application_name

    before_processes = set(list_application_process_names(connection))

    # 1) Create the application process.
    process = _create_data_object(atm_relation, pua, "ApplicationProcess")
    if process is None:
        return {
            "error": True,
            "detail": (
                "Could not create an ApplicationProcess child on the "
                "ProcessingUnitApplication via either GetCreatableTypes/"
                "CreateDataObject or CreateChild."
            ),
        }

    # 2) Optional rename (do this before flipping ProvideDefaultTask so the
    # auto-created default task can pick up a meaningful default name based
    # on the application process name).
    if name:
        try:
            process.Name = name
        except Exception as exc:
            _log.warning("Could not rename application process to '%s': %s", name, exc)

    # 3) Turn it into an "Application Process providing default task" by
    # toggling the dedicated property. ConfigurationDesk creates the
    # periodic task + runnable function automatically.
    if provide_default_task:
        default_task_set, default_task_property = _set_provide_default_task(process)
    else:
        default_task_set, default_task_property = False, ""

    # Wait until the new application process becomes observable.
    verified, processes_after = wait_for_state(
        lambda: list_application_process_names(connection),
        lambda names: bool(set(names) - before_processes),
        timeout_s=120.0,
    )

    try:
        process_name = process.Name
    except Exception:
        process_name = name

    default_task_name = _find_default_task_name(process) if default_task_set else None

    # 4) Assign the new application process to bus configurations.
    bus_config_assignments, missing_bus_configs = _assign_process_to_bus_configs(
        connection, process, process_name, bus_config_names
    )

    result: dict[str, Any] = {
        "process_name": process_name,
        "processing_unit_application": pua_name,
        "provide_default_task": provide_default_task,
        "default_task_set": default_task_set,
        "default_task_property": default_task_property,
        "default_task_name": default_task_name,
        "verified": verified,
        "created_processes": sorted(set(processes_after) - before_processes),
    }
    if bus_config_assignments:
        result["bus_config_assignments"] = bus_config_assignments
    if missing_bus_configs:
        result["missing_bus_configs"] = missing_bus_configs
    return result


def list_models(connection) -> list[str]:
    """List all models in the current project topology."""
    return list_model_names(connection)


def add_model_to_signal_chain(connection, model_name: str) -> dict[str, Any]:
    """Add all model port blocks of a model to the signal chain.

    Sets ``IsInApplication = True`` on the model's root node in the model
    topology, which causes ConfigurationDesk to include every model port
    block of that model in the signal chain.
    """
    mt = connection.model_topology
    model = mt.Item(model_name)
    model.IsInApplication = True
    _log.info("Added all model port blocks of model '%s' to the signal chain", model_name)
    return {"model_name": model_name, "scope": "all_port_blocks"}


def _model_port_block_not_found(
    model_name: str, port_block_name: str, refs: list[ModelPortBlockRef]
) -> dict[str, Any]:
    return {
        "error": True,
        "reason": "model_port_block_not_found",
        "available_port_blocks": distinct_paths(refs),
        "detail": (
            f"Model '{model_name}' does not expose a model port block named '{port_block_name}'."
        ),
    }


def add_model_port_block_to_signal_chain(
    connection, model_name: str, port_block_name: str
) -> dict[str, Any]:
    """Add a single named model port block of a model to the signal chain.

    Sets ``IsInApplication = True`` on the model port block addressed by
    *port_block_name* (a bare name or a hierarchy path). A bare name that
    matches blocks at several hierarchy levels is rejected as ambiguous.
    """
    refs = collect_model_port_blocks(connection.model_topology.Item(model_name), model_name)
    matches = match_model_port_blocks(refs, model_name, port_block_name)
    if not matches:
        return _model_port_block_not_found(model_name, port_block_name, refs)
    if len(distinct_parent_paths(matches)) > 1:
        return ambiguous_hierarchy_error(model_name, port_block_name, matches)

    # Same-level duplicates (e.g. an FMU 'FIR' inport and outport block) are
    # indistinguishable by name and path, so all of them are added.
    for ref in matches:
        ref.block.IsInApplication = True
    paths = distinct_paths(matches)
    _log.info("Added model port block(s) %s of model '%s' to the signal chain", paths, model_name)
    return {
        "model_name": model_name,
        "port_block_name": port_block_name,
        "port_block_path": paths[0],
        "port_blocks_added": len(matches),
        "scope": "single_port_block",
    }


def list_model_port_blocks(connection, model_name: str) -> list[dict[str, str]]:
    """Return all model port blocks of *model_name* with their hierarchy paths.

    Recurses into subsystems, so model port blocks nested below the model's
    root level are included. Each entry carries the block ``name``, its
    ``path`` (``<model>/<subsystem>/.../<block>``), and the ``identifier`` to
    pass to other tools: the bare name when it is unique across hierarchy
    levels, otherwise the full path.
    """
    refs = collect_model_port_blocks(connection.model_topology.Item(model_name), model_name)
    ambiguous = names_at_multiple_levels(refs)
    return [
        {"name": ref.name, "path": ref.path, "identifier": block_identifier(ref, ambiguous)}
        for ref in refs
    ]


# Read-only model port properties documented in the ConfigurationDesk User
# Interface Reference ("Model Port Properties"); keys are normalized names.
_MODEL_PORT_PROPERTIES = {
    "porttype": "port_type",
    "datatype": "data_type",
    "datawidth": "data_width",
    "signalid": "signal_id",
    "description": "description",
    "unit": "unit",
    "variablesize": "variable_size",
}


def _read_model_port_properties(port: Any) -> dict[str, Any]:
    properties = getattr(port, "Properties", None)
    if properties is None:
        return {}
    values: dict[str, Any] = {}
    for handle in iter_properties(properties):
        key = _MODEL_PORT_PROPERTIES.get(normalize_property_name(getattr(handle, "Name", "") or ""))
        if key is None:
            continue
        try:
            values[key] = handle.Value
        except Exception:
            values[key] = None
    return values


def list_model_ports(
    connection, model_name: str, port_block_name: Optional[str] = None
) -> dict[str, Any]:
    """Return the model ports contained in the model port blocks of a model.

    Model ports are the children of a model port block: data inports, data
    outports, runnable function ports, and configuration ports. Each entry
    carries the owning block plus the read-only properties ConfigurationDesk
    exposes for a model port.

    Pass *port_block_name* (a bare name or a hierarchy path) to restrict the
    result to the matching model port blocks. A bare name matches blocks at
    every hierarchy level; each entry's ``port_block_path`` tells them apart.

    ``ports`` lists the direct children of each model port block. ``leaf_ports``
    lists every model port, including ports nested in port groups, with the
    ``port_path`` inside its model port block.
    """
    refs = collect_model_port_blocks(connection.model_topology.Item(model_name), model_name)
    if port_block_name:
        refs_to_scan = match_model_port_blocks(refs, model_name, port_block_name)
        if not refs_to_scan:
            return _model_port_block_not_found(model_name, port_block_name, refs)
    else:
        refs_to_scan = refs

    ports: list[dict[str, Any]] = []
    scanned: list[str] = []
    for ref in refs_to_scan:
        scanned.append(ref.path)
        for port in ref.block:
            try:
                entry: dict[str, Any] = {
                    "name": port.Name,
                    "port_block_name": ref.name,
                    "port_block_path": ref.path,
                }
            except Exception:
                _log.warning(
                    "Could not enumerate model ports of block '%s' on model '%s'",
                    ref.path,
                    model_name,
                )
                continue
            entry.update(_read_model_port_properties(port))
            ports.append(entry)

    leaf_ports: list[dict[str, Any]] = []
    for ref in refs_to_scan:
        for path, port in iter_leaf_ports(ref.block):
            port_path = PATH_SEPARATOR.join(path)
            entry = {
                "name": path[-1],
                "port_path": port_path,
                "port_block_name": ref.name,
                "port_block_path": ref.path,
                "full_path": f"{ref.path}{PATH_SEPARATOR}{port_path}",
            }
            entry.update(_read_model_port_properties(port))
            leaf_ports.append(entry)

    return {
        "model_name": model_name,
        "port_blocks_scanned": scanned,
        "ports": ports,
        "count": len(ports),
        "leaf_ports": leaf_ports,
    }


def _resolve_port_endpoint(
    connection, model_name: str, port_block_name: str, port_path: str
) -> dict[str, Any]:
    """Resolve ``model / model port block / port path`` to one model port.

    Returns the endpoint, or an ``{"error": True, ...}`` dict. Model port blocks
    with the same name at the same hierarchy level (e.g. the inport and outport
    model port blocks of an FMU) are told apart by *port_path*.
    """
    refs = collect_model_port_blocks(connection.model_topology.Item(model_name), model_name)
    matches = match_model_port_blocks(refs, model_name, port_block_name)
    if not matches:
        return _model_port_block_not_found(model_name, port_block_name, refs)
    if len(distinct_parent_paths(matches)) > 1:
        return ambiguous_hierarchy_error(model_name, port_block_name, matches)

    found = []
    for ref in matches:
        port = find_port(ref.block, port_path)
        if port is not None:
            found.append((ref, port))
    if len(found) != 1:
        available = [
            PATH_SEPARATOR.join(path) for ref in matches for path, _ in iter_leaf_ports(ref.block)
        ]
        block_path = matches[0].path
        if not found:
            return {
                "error": True,
                "reason": "model_port_not_found",
                "available_port_paths": available,
                "detail": (
                    f"Model port '{port_path}' not found in model port block '{block_path}'."
                ),
            }
        return {
            "error": True,
            "reason": "ambiguous_model_port",
            "available_port_paths": available,
            "detail": (
                f"Model port '{port_path}' exists {len(found)} times in the model port blocks "
                f"at '{block_path}'."
            ),
        }

    ref, port = found[0]
    normalized = normalize_block_path(port_path)
    return {
        "model_name": model_name,
        "port_block_path": ref.path,
        "port_path": normalized,
        "port_name": normalized.split(PATH_SEPARATOR)[-1],
        "full_path": f"{ref.path}{PATH_SEPARATOR}{normalized}",
        "_block": ref.block,
        "_port": port,
    }


def _public(endpoint: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in endpoint.items() if not key.startswith("_")}


def _is_in_application(block: Any) -> bool:
    try:
        return bool(block.IsInApplication)
    except Exception:
        return False


def _same_object(first: Any, second: Any) -> bool:
    try:
        return bool(first.Equals(second))
    except Exception:
        return first is second


def _is_connected(port: Any, other: Any) -> bool:
    try:
        connected = list(port.ConnectedObjects)
    except Exception:
        return False
    return any(_same_object(obj, other) for obj in connected)


def _com_error_message(exc: Exception) -> str:
    """Return the description ConfigurationDesk attached to a COM exception."""
    excepinfo = getattr(exc, "excepinfo", None)
    if excepinfo is None and len(getattr(exc, "args", ())) > 2:
        excepinfo = exc.args[2]
    if isinstance(excepinfo, tuple) and len(excepinfo) > 2 and excepinfo[2]:
        return str(excepinfo[2])
    return str(exc)


def connect_model_port_to_model_port(
    connection,
    source_model_name: str,
    source_port_block_name: str,
    source_port_path: str,
    target_model_name: str,
    target_port_block_name: str,
    target_port_path: str,
) -> dict[str, Any]:
    """Map one model port to another model port, as a manual mapping line does.

    ``ActiveApplication.ConnectObjects`` applies ConfigurationDesk's mapping
    rules itself and raises an exception for mappings it refuses. For a created
    link, the conflicts that appeared with it are read from the conflict export,
    which carries the Conflicts Viewer texts. ConnectObjects also adds model
    port blocks that are not yet in the signal chain.
    """
    source = _resolve_port_endpoint(
        connection, source_model_name, source_port_block_name, source_port_path
    )
    if source.get("error"):
        return {**source, "endpoint": "source"}
    target = _resolve_port_endpoint(
        connection, target_model_name, target_port_block_name, target_port_path
    )
    if target.get("error"):
        return {**target, "endpoint": "target"}

    endpoints = (source, target)
    in_application_before = [_is_in_application(e["_block"]) for e in endpoints]
    conflicts_before = export_conflict_tree(connection)
    try:
        connection.active.ConnectObjects(source["_port"], target["_port"])
    except Exception as exc:
        message = _com_error_message(exc)
        if "ConnectObjects: Cannot connect" not in message:
            raise
        return {
            "error": True,
            "reason": "connect_refused",
            "configurationdesk_message": message,
            "source": _public(source),
            "target": _public(target),
            "detail": (
                f"ConfigurationDesk refused to connect '{source['full_path']}' to "
                f"'{target['full_path']}': {' '.join(message.split())}"
            ),
        }

    added = [
        endpoint["port_block_path"]
        for endpoint, was_in_application in zip(endpoints, in_application_before)
        if not was_in_application and _is_in_application(endpoint["_block"])
    ]
    result = {
        "source": _public(source),
        "target": _public(target),
        "connected": _is_connected(source["_port"], target["_port"]),
        "blocks_added_to_signal_chain": list(dict.fromkeys(added)),
    }
    try:
        result["new_conflicts"] = new_conflicts(conflicts_before, export_conflict_tree(connection))
    except Exception as exc:
        result["conflicts_read_error"] = _com_error_message(exc)
    return result


# PortType values of data ports: 2 = inport, 3 = outport.
_PORT_TYPE_DIRECTIONS = {"2": "inport", "3": "outport"}


def _port_direction(port: Any) -> Optional[str]:
    return _PORT_TYPE_DIRECTIONS.get(str(_read_model_port_properties(port).get("port_type")))


def _block_direction(block: Any) -> Optional[str]:
    """Return 'inport' or 'outport' when all model ports of *block* share that direction."""
    directions = {_port_direction(port) for _, port in iter_leaf_ports(block)}
    return directions.pop() if len(directions) == 1 else None


def list_model_connections(connection, model_name: Optional[str] = None) -> list[dict[str, Any]]:
    """List each model-port mapping once, optionally restricted to links involving *model_name*.

    Reads each model port's ``Links`` and their ``ICaLink.First``/``Second``
    (ConfigurationDesk Automating Tool Handling: ICaLink). First and Second do
    not define the data direction: if the first port is a data outport it is
    the source, otherwise the second port is.
    """
    endpoints: list[tuple[Any, dict[str, Any]]] = []
    by_name: dict[str, list[int]] = {}
    for model in connection.model_topology:
        for ref in collect_model_port_blocks(model, model.Name):
            for path, port in iter_leaf_ports(ref.block):
                port_path = PATH_SEPARATOR.join(path)
                endpoint = {
                    "model_name": model.Name,
                    "port_block_name": ref.name,
                    "port_block_path": ref.path,
                    "port_name": path[-1],
                    "port_path": port_path,
                    "full_path": f"{ref.path}{PATH_SEPARATOR}{port_path}",
                    "direction": _port_direction(port),
                }
                by_name.setdefault(port.Name, []).append(len(endpoints))
                endpoints.append((port, endpoint))

    def locate(port: Any) -> Optional[int]:
        for index in by_name.get(port.Name, []):
            if endpoints[index][0].Equals(port):
                return index
        return None

    seen: set[tuple[int, int]] = set()
    connections: list[dict[str, Any]] = []
    for port, endpoint in endpoints:
        if model_name is not None and endpoint["model_name"] != model_name:
            continue
        for link in port.Links:
            first_index, second_index = locate(link.First), locate(link.Second)
            if first_index is None or second_index is None:
                continue
            key = min(first_index, second_index), max(first_index, second_index)
            if key in seen:
                continue
            seen.add(key)
            first, second = endpoints[first_index][1], endpoints[second_index][1]
            source, target = (first, second) if first["direction"] == "outport" else (second, first)
            connections.append(
                {
                    "name": f"{source['full_path']} -> {target['full_path']}",
                    "source": source,
                    "target": target,
                    "type": "model_port_mapping",
                }
            )
    return connections


def _resolve_group_endpoint(
    connection,
    model_name: str,
    port_block_name: str,
    group_path: str,
    direction: Optional[str],
) -> dict[str, Any]:
    """Resolve ``model / model port block [/ port group path]`` to its endpoint.

    The endpoint is the model port block or a port group inside it. Returns the
    endpoint, or an ``{"error": True, ...}`` dict. Model port blocks with the
    same name at the same hierarchy level are told apart by *direction* or by a
    *group_path* that exists in only one of them.
    """
    refs = collect_model_port_blocks(connection.model_topology.Item(model_name), model_name)
    matches = match_model_port_blocks(refs, model_name, port_block_name)
    if not matches:
        return _model_port_block_not_found(model_name, port_block_name, refs)
    if len(distinct_parent_paths(matches)) > 1:
        return ambiguous_hierarchy_error(model_name, port_block_name, matches)

    candidates = [(ref, _block_direction(ref.block)) for ref in matches]
    if direction:
        candidates = [(ref, d) for ref, d in candidates if d == direction]
        if not candidates:
            return {
                "error": True,
                "reason": "model_port_block_not_found",
                "available_port_blocks": distinct_paths(refs),
                "detail": (
                    f"Model '{model_name}' has no {direction} model port block named "
                    f"'{port_block_name}'."
                ),
            }

    normalized = normalize_block_path(group_path)
    found = []
    for ref, block_direction in candidates:
        node = find_node(ref.block, normalized)
        if node is None:
            continue
        if node is not ref.block and is_model_port(node):
            return {
                "error": True,
                "reason": "path_is_model_port",
                "detail": (
                    f"'{ref.path}/{normalized}' is a single model port, not a model port "
                    "block or port group."
                ),
            }
        found.append((ref, block_direction, node))

    if not found:
        return {
            "error": True,
            "reason": "port_group_not_found",
            "available_group_paths": [
                PATH_SEPARATOR.join(path)
                for ref, _ in candidates
                for path in iter_port_groups(ref.block)
            ],
            "detail": f"Port group '{normalized}' not found in model port block '{matches[0].path}'.",
        }
    if len(found) > 1:
        return {
            "error": True,
            "reason": "ambiguous_same_level_port_blocks",
            "candidates": [
                {"port_block_path": ref.path, "direction": block_direction}
                for ref, block_direction, _ in found
            ],
            "detail": (
                f"Model '{model_name}' has {len(found)} model port blocks named "
                f"'{port_block_name}' at '{matches[0].parent_path}'."
            ),
        }

    ref, block_direction, node = found[0]
    full_path = f"{ref.path}{PATH_SEPARATOR}{normalized}" if normalized else ref.path
    return {
        "model_name": model_name,
        "port_block_path": ref.path,
        "group_path": normalized,
        "direction": block_direction,
        "full_path": full_path,
        "_block": ref.block,
        "_node": node,
    }


def _has_links(port: Any) -> bool:
    try:
        return len(list(port.ConnectedObjects)) > 0
    except Exception:
        return False


def _object_path(connection, obj: Any) -> str:
    """Best-effort hierarchy path of a model topology object, walking Parent up to its model."""
    try:
        models = list(connection.model_topology)
    except Exception:
        models = []
    parts: list[str] = []
    node = obj
    for _ in range(64):
        name = _element_name(node)
        if not name:
            break
        parts.append(name)
        if any(_same_object(node, model) for model in models):
            break
        try:
            node = node.Parent
        except Exception:
            break
        if node is None:
            break
    return PATH_SEPARATOR.join(reversed(parts))


def connect_model_port_block_to_model_port_block(
    connection,
    source_model_name: str,
    source_port_block_name: str,
    source_group_path: str,
    source_direction: Optional[str],
    target_model_name: str,
    target_port_block_name: str,
    target_group_path: str,
    target_direction: Optional[str],
) -> dict[str, Any]:
    """Map all name-matching ports of two model port blocks or port groups.

    Mirrors dragging one parent port onto another in the signal chain:
    ``Algorithms.ConnectObjectsAutomatically`` pairs ports by name (also in
    nested port groups), maps outports to inports, skips inports that already
    have a source, keeps existing links, and returns only the new links. The
    conflicts are read once before and once after the operation.
    """
    source = _resolve_group_endpoint(
        connection, source_model_name, source_port_block_name, source_group_path, source_direction
    )
    if source.get("error"):
        return {**source, "endpoint": "source"}
    target = _resolve_group_endpoint(
        connection, target_model_name, target_port_block_name, target_group_path, target_direction
    )
    if target.get("error"):
        return {**target, "endpoint": "target"}

    endpoints = (source, target)
    side_ports = [
        [
            (f"{endpoint['full_path']}{PATH_SEPARATOR}{PATH_SEPARATOR.join(path)}", port)
            for path, port in iter_leaf_ports(endpoint["_node"])
        ]
        for endpoint in endpoints
    ]
    already_connected = [[_has_links(port) for _, port in ports] for ports in side_ports]
    in_application_before = [_is_in_application(e["_block"]) for e in endpoints]
    conflicts_before = export_conflict_tree(connection)

    created = connection.algorithms.ConnectObjectsAutomatically(
        source["_node"], target["_node"], ""
    )

    def locate(port: Any) -> tuple[int, int]:
        for side, ports in enumerate(side_ports):
            for index, (_, candidate) in enumerate(ports):
                if _same_object(candidate, port):
                    return side, index
        return -1, -1

    def path_of(port: Any, end: tuple[int, int]) -> str:
        side, index = end
        return side_ports[side][index][0] if side >= 0 else _object_path(connection, port)

    links = []
    other_links = []
    linked: set[tuple[int, int]] = set()
    for link in list(created or []):
        first, second = link.First, link.Second
        first_end, second_end = locate(first), locate(second)
        ends = sorted((first_end, second_end))
        linked.update(end for end in ends if end[0] >= 0)
        if [side for side, _ in ends] != [0, 1]:
            other_links.append(
                {
                    "first_port": path_of(first, first_end),
                    "second_port": path_of(second, second_end),
                    "port_names": sorted({_element_name(first), _element_name(second)} - {""}),
                    "connected": _is_connected(first, second),
                }
            )
            continue
        (_, source_index), (_, target_index) = ends
        source_path, source_port = side_ports[0][source_index]
        target_path, target_port = side_ports[1][target_index]
        links.append(
            {
                "source_port": source_path,
                "target_port": target_path,
                "port_name": source_path.rsplit(PATH_SEPARATOR, 1)[-1],
                "connected": _is_connected(source_port, target_port),
            }
        )

    unconnected = [
        {
            "side": ("source", "target")[side],
            "port": path,
            "already_connected": already_connected[side][index],
        }
        for side, ports in enumerate(side_ports)
        for index, (path, _) in enumerate(ports)
        if (side, index) not in linked
    ]
    added = [
        endpoint["port_block_path"]
        for endpoint, was_in_application in zip(endpoints, in_application_before)
        if not was_in_application and _is_in_application(endpoint["_block"])
    ]
    result: dict[str, Any] = {
        "source": _public(source),
        "target": _public(target),
        "links": links,
        "other_links": other_links,
        "unconnected_ports": unconnected,
        "blocks_added_to_signal_chain": list(dict.fromkeys(added)),
    }
    try:
        result["new_conflicts"] = new_conflicts(conflicts_before, export_conflict_tree(connection))
    except Exception as exc:
        result["conflicts_read_error"] = _com_error_message(exc)
    return result
