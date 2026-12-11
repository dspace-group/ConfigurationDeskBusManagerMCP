# -*- coding: utf-8 -*-
"""Individual (single-task) prompts for the ConfigurationDesk MCP Server.

Each prompt covers ONE focused task built around a commonly used tool. They are
deliberately lean: no "next steps" or "compose into a flow" sections — the single
end-to-end use case lives in ``configurationdesk_prompts.bus_manager_restbus_simulation``.

The set is chosen to cover the most-used tools across the several use cases
(project, matrix, bus config, features, model, application process, port wiring,
bus/analog hardware, inspection/manipulation, conflicts, build, read-only inspect).

Every prompt starts by ensuring ConfigurationDesk is running so it can be invoked
standalone, in any order.

For domain knowledge (feature catalog, XPath patterns, property names, tool
selection), see the ``configurationdesk://reference/*`` resources.
"""

from sources.server.app import mcp

_ENSURE_RUNNING = """\
## Step 0 — Ensure ConfigurationDesk is running
If ConfigurationDesk is not already running, call `start_configurationdesk`
(visible=true) first. It is idempotent — safe to call if it is already up.
If it FAILS, call `diagnose_connection` (do NOT retry blindly) and report back."""


@mcp.prompt(
    name="create_project",
    description="Single task: create or open a ConfigurationDesk project and add an active application",
)
def create_project(
    project_name: str = "MyProject",
    project_root: str = "D:/Projects",
    application_name: str = "Application1",
) -> str:
    return f"""\
# Create or Open a Project

Goal: get a project with an ACTIVE application — required before any matrix,
bus, model, or hardware work.

{_ENSURE_RUNNING}

## Step 1 — Set the project root (optional)
Call `set_project_root` with path="{project_root}". Skip to use the default
location. The folder is created if it does not exist.

## Step 2 — Create or open the project
- New → `create_project` with name="{project_name}" (set replace=true to overwrite).
- Existing → `open_project` with name="{project_name}".
The project is opened and activated automatically.

## Step 3 — Add an application
Call `add_application` with name="{application_name}". An application is REQUIRED
and is auto-activated. (If applications already exist, use `list_applications`
then `activate_application`.)

## Verify
Call `get_application_status` and confirm the project and application are active.
"""


@mcp.prompt(
    name="load_communication_matrix",
    description="Single task: add a communication database (ARXML/DBC/LDF) and explore its clusters, ECUs, and signals",
)
def load_communication_matrix(
    matrix_path: str = "D:/Databases/vehicle_can.arxml",
    ecu_name: str = "ECU1",
) -> str:
    return f"""\
# Load a Communication Matrix

Goal: import the network definition (clusters, ECUs, frames, PDUs, signals) that
is the basis for any bus configuration.

{_ENSURE_RUNNING}

## Step 1 — Add the matrix file
Call `add_communication_matrix` with path="{matrix_path}".
Formats: .arxml (AUTOSAR, most common), .dbc (CAN), .ldf (LIN).
Multiple matrices can be loaded.

## Step 2 — Explore the hierarchy
- `list_matrices` — all loaded clusters and ECUs.
- `find_matrix_elements` with element_type="BusEcu" — every ECU.
- `find_matrix_elements` with xpath="//BusCanCommunicationCluster" — CAN clusters.
- `find_matrix_elements` with xpath='//BusEcu[@Name="{ecu_name}"]//BusISignalIPdu' — one ECU's PDUs.

See the `configurationdesk://reference/xpath` resource for ready-made patterns.

## Updating a matrix that is already assigned
If a bus configuration already uses an older version of this matrix, load the
new file with `add_communication_matrix`, then call
`replace_communication_matrix_assignment` with the bus configuration name and
the new matrix name from `list_matrices` (add `assigned_matrix_name` when several
matrices are assigned). Review `deprecated_nodes` and run `check_conflicts`.
Do NOT remove and re-assign the matrix — that discards the bus configuration
structure.
"""


@mcp.prompt(
    name="create_bus_configuration",
    description="Single task: create a bus configuration and assign ECUs for restbus simulation",
)
def create_bus_configuration(
    bus_config_name: str = "CAN_Restbus",
    dut_ecu_name: str = "DUT_ECU",
) -> str:
    return f"""\
# Create a Bus Configuration

Goal: build the simulation setup for a network. A bus configuration has three
parts: Simulated ECUs (restbus), Inspection (monitor RX), Manipulation (override TX).

{_ENSURE_RUNNING}

## Step 1 — Create the configuration
Call `create_bus_configuration` with name="{bus_config_name}".
(NOT `create_io_function_block` — that creates hardware I/O blocks.)

## Step 2 — Assign ECUs
- All ECUs except the DUT (restbus):
  `assign_ecu_to_bus_config` with bus_config_name="{bus_config_name}", ecu_xpath="//BusEcu", exclude_list="{dut_ecu_name}", part="simulated".
- Specific ECUs:
  `assign_ecu_to_bus_config` with bus_config_name="{bus_config_name}", ecu_names=["ECU_A","ECU_B"].
- Whole cluster, or EXACT PDU/signal (keep named scope literal):
  `assign_matrix_to_bus_config` with a precise matrix_xpath, e.g. '//BusCanCommunicationCluster[@Name="MyCluster"]'.
Use the `part` argument ('simulated' / 'inspection' / 'manipulation') to scope it.

## Verify
Call `find_bus_config_elements` with element_type="BusEcu", bus_config_name="{bus_config_name}".
"""


@mcp.prompt(
    name="add_feature_to_bus_element",
    description="Single task: add and configure a bus configuration feature (signal value, frame, PDU enable, controller enable, etc.) on the correct element",
)
def add_feature_to_bus_element(
    bus_config_name: str = "CAN_Restbus",
    feature_type: str = "signal_values",
) -> str:
    feature_guides = {
        "signal_values": (
            "BusISignalValueAccess",
            "BusISignal",
            "Physical value access for signals. In ports for TX signals, Out ports for RX signals. MOST COMMON.",
        ),
        "frame_access": (
            "BusFrameAccess",
            "BusISignalIPdu",
            "Raw frame access (ID, length, raw bytes, CAN-FD flags). Applies to TX and RX PDUs.",
        ),
        "pdu_enable": (
            "BusPduEnableAccess",
            "BusISignalIPdu",
            "Runtime enable/disable of TX PDU transmission. TX direction only.",
        ),
        "controller_enable": (
            "BusCommunicationControllerEnableAccess",
            "BusCanCommunicationController",
            "Runtime enable/disable of the bus communication controller (CAN or LIN).",
        ),
        "rx_status": (
            "BusPduRxStatusAccess",
            "BusISignalIPdu",
            "Reception status monitoring for RX PDUs. Use BusPduRxStatusInspection in the Inspection part.",
        ),
    }
    feature_name, target_type, description = feature_guides.get(
        feature_type, feature_guides["signal_values"]
    )

    return f"""\
# Add & Configure a Bus Feature: {feature_type}

Goal: add run-time capability to bus configuration elements. Each feature exposes
function ports for model connection.

Selected feature: **{feature_name}** (target element: {target_type})
{description}

{_ENSURE_RUNNING}

## Step 1 — Confirm the target exists
Call `find_bus_config_elements` with element_type="{target_type}",
bus_config_name="{bus_config_name}". If empty, assign ECUs first
(see the `create_bus_configuration` prompt).

## Step 2 — Add the feature
Call `add_feature_to_bus_element` with feature_name="{feature_name}",
element_type="{target_type}", bus_config_name="{bus_config_name}".

### Targeting options
- By name: element_name="EngineData".
- By XPath: element_xpath='//BusISignalIPdu[@Name="EngineData" and @Direction="TX"]'.
- TX only: element_xpath='//BusISignalIPdu[@Direction="TX"]'.

## Step 3 — Configure feature values (when required)
- Feature-node values (Countdown start value, Feature switch, Overwrite value,
  Offset value, manipulation Length) → `set_bus_config_element_property`.
- Communication-matrix values (PDU/signal Length, signal Initial value) → `set_matrix_element_property`.
- Function port values (IsMappable, IsTestAutomationSupportEnabled, InitialValue) → `set_function_port_property`.

## Verify
Call `find_bus_config_elements` with xpath="//FunctionPort" to inspect the exposed
ports. Do NOT call `generate_bus_containers` just to make ports visible.

The full feature catalog is in the `configurationdesk://reference/features` resource.
"""


@mcp.prompt(
    name="add_behavior_model",
    description="Single task: add a behavior model (.slx/.mdl/.sic/.bsc/.fmu), analyze it, and expose its ports in the signal chain",
)
def add_behavior_model(
    model_path: str = "D:/Models/plant_model.slx",
    model_name: str = "plant_model",
) -> str:
    return f"""\
# Add a Behavior Model

Goal: bring a plant/controller model into the application so its ports can be
wired to bus or I/O function ports.

{_ENSURE_RUNNING}

## Step 1 — Add the model
Call `add_model` with paths=["{model_path}"]. Choose `application_process_mode` from the
request: "per_model" (default, one preconfigured application process per model),
"none", "existing" (add to an existing application process), or "new_shared" (one new
application process for all listed models). Several model files can be added in one call.
- .slx / .mdl — Simulink model (analyzed automatically while being added).
- .sic — Simulink implementation container.
- .bsc — Bus simulation container. Contains configured bus communication. It can be used to implement 
the bus communication in a real-time application (RTA) or offline simulation application (OSA).
- .fmu — Functional Mock-up Unit (FMI-based model implementation).

## Step 2 — Re-analyze (Simulink model only, when needed)
`add_model` already analyzes Simulink models. Call `analyze_models` only after the
Simulink model changed. Skip for .sic/.bsc/.fmu.

## Step 3 — Inspect
- `list_models` — confirm the model and its model analysis state.
- `list_model_port_blocks` with model_name="{model_name}" — the available model port blocks.

## Step 4 — Expose model port blocks in the signal chain
- All model port blocks → `add_model_to_signal_chain` with model_name="{model_name}".
- One model port block → `add_model_port_block_to_signal_chain` with model_name="{model_name}" and the exact port_block_name.
"""


@mcp.prompt(
    name="create_application_process",
    description="Single task: create an application process (with or without a default periodic task), optionally assigned to bus configurations or a specific model",
)
def create_application_process(
    process_name: str = "Restbus_ApplicationProcess",
    bus_config_name: str = "CAN_Restbus",
) -> str:
    return f"""\
# Create an Application Process

Goal: provide execution scheduling — mirrors the UI commands
'New → Application Process (Providing Default Task)' and 'New → Application Process'.

{_ENSURE_RUNNING}

## Processing unit application
The application process is created on a processing unit application of the
executable application. Pass `processing_unit_application` when the user names
one. Otherwise: if none exists, one is created and used; if exactly one exists,
it is used; if several exist, the user is asked which one to use.

## Step 1 — Create the application process
Call `create_application_process` with name="{process_name}".

## Default task
- `provide_default_task=true` → 'Provide default task' = true, so a periodic default
  task with a resolved runnable function is created automatically. Required when
  working WITHOUT a behavior model (restbus simulation, wire testing).
- `provide_default_task=false` → bare application process; its tasks can be provided by
  assigned model implementations, can be created and configured automatically using the
  Optimize Configuration command for application processes with models, or can be
  created manually.
- Always send the parameter when the request already states it ('with default task'
  → true, 'without default task' → false). Omitting it re-asks the user for an
  answer that was already given.
- Omit the parameter only when it was never stated → the server asks the user; if no
  answer is received, a default task is created.

## Several application processes in one request
Call `create_application_process` once per application process, carrying that
application process's own `name` and its own `provide_default_task` value into
each call.

## Bus-config assignment
- Omit `bus_config_names` → assigned to ALL existing bus configurations.
- Scope it → pass bus_config_names=["{bus_config_name}"].
- Skip assignment → pass an empty list [].

## Model-driven alternative
For an application process pre-configured for ONE behavior model, call
`create_preconfigured_application_process` with model_name="<model>" instead.
"""


@mcp.prompt(
    name="connect_model_port_blocks",
    description="Single task: wire bus/I/O function ports to behavior-model port blocks (automatic name matching or a specific pair), or connect model ports or model port blocks to each other",
)
def connect_model_port_blocks(
    model_name: str = "plant_model",
    bus_config_name: str = "CAN_Restbus",
) -> str:
    return f"""\
# Connect Model Port Blocks

Goal: establish the data flow between function ports (bus or analog/digital I/O)
and the model port blocks in the signal chain.

{_ENSURE_RUNNING}

## Prerequisite
- The model port blocks are in the signal chain (see `add_behavior_model`).
- Function blocks/ports exist (bus features or I/O function blocks).
- If a model port block is named without its model, find the model with `list_models`
  and `list_model_port_blocks` for each model — do NOT ask the user. Ask only when
  several models or hierarchy levels contain the name.

## Step 1 — Make bus function ports mappable (if needed)
Call `set_function_port_property` with property_name="IsMappable", value=true,
bus_config_name="{bus_config_name}". When exact ports are named, prefer `port_xpath`
over the coarse `feature_type` selector. If this fails, re-run
`find_bus_config_elements` to verify the actual port names/XPath — do NOT use
`generate_bus_containers` as recovery.

## Step 2 — Auto-connect by name (recommended)
Call `auto_connect_function_blocks_to_model_port_blocks` to match function
ports to model ports by name across the project.

## Step 3 — Connect a specific pair
1. `list_model_port_blocks` with model_name="{model_name}" for exact names, and
   `list_model_ports` for model port names and directions.
2. `connect_function_block_port_to_model_port` with function_block_name="...",
   function_block_port_name="...", model_name="{model_name}", model_port_block_name="...".
   Add model_port_name="..." when several model port blocks share the same name.
   If the block name exists at several hierarchy levels (e.g. at the model root and in a
   subsystem), ask the user which one is meant and pass its full path, e.g.
   model_port_block_name="{model_name}/Subsystem/Block".

## Step 4 — Connect a model port to another model port (model communication)
1. `list_model_ports` for both models; take `port_path` from `leaf_ports` (ports can be
   nested in port groups, e.g. "Group/Speed").
2. `connect_model_port_to_model_port` with source_model_name, source_port_block_name,
   source_port_path, target_model_name, target_port_block_name, target_port_path.
3. Report the result exactly as returned: status "compatible"; status "warning" with the
   `warnings` messages; status "unknown" (link created, but its conflicts could not be
   read; do NOT repeat the connection, call `check_conflicts` instead); or
   MAPPING_REFUSED with `configurationdesk_message` (no link was created; report the
   message unchanged). Do NOT retry a refused pair.

## Step 5 — Connect a whole model port block or port group by matching port names
1. `connect_model_port_block_to_model_port_block` with, for each side, the model name, the
   model port block, and optionally a group path inside it (e.g. "StrucPort/SineWaveBus1").
   ConfigurationDesk pairs the ports by name and maps outports to inports; the order of the
   two sides does not matter. Pass `*_port_block_direction` ("inport"/"outport") only when the
   tool reports AMBIGUOUS_TARGET for model port blocks with the same name at the same level,
   after asking the user which model port block is meant.
2. Report the created `links` with their `warnings`, any `other_links` (links ConfigurationDesk
   created outside the two sides), and the `unconnected_ports`. Status
   "nothing_connected" means no unconnected ports with matching names were found.

## Verify
Call `check_conflicts` to confirm nothing is left unconnected.
"""


@mcp.prompt(
    name="check_and_resolve_conflicts",
    description="Single task: run the conflict check and apply the common fixes before generating containers or building",
)
def check_and_resolve_conflicts() -> str:
    return f"""\
# Check & Resolve Conflicts

Goal: surface configuration issues and fix them before container generation or build.

{_ENSURE_RUNNING}

## Step 1 — Check
Call `get_conflicts_snapshot`. Report conflicts grouped by context set, identified by
name, context path, and property (never by conflict_id). If it returns
CONFLICT_API_UNAVAILABLE (ConfigurationDesk older than 2026-B), call `check_conflicts`
instead and use the common fixes in Step 3.

## Step 2 — Solve conflicts with suggested values
Call `solve_all_conflicts`. It applies every applicable suggestion, including those of
conflicts created along the way, and never undoes its own changes. (To solve a single
conflict, call `solve_conflict` with its name, context_path, and property.) For a
`solve_conflict` response that lists new_conflicts, solve those next the
same way, except entries with would_undo_this_change=true (their suggestion would bring
the solved conflict back): report that trade-off to the user instead. Never solve the
same conflict twice in one run.

## Step 3 — Solve conflicts without a usable suggestion
For each unsolved conflict with reason_code NO_SUGGESTED_VALUE (or a `solve_conflict`
NO_SUGGESTED_VALUE response):
1. Read details.description first. If it is empty, look up the remedy: if a dSPACE
   documentation tool is available, search the "ConfigurationDesk Conflicts"
   documentation for the conflict name and read its "Remedy" section. Otherwise use
   `get_conflict_details` (affected object and role, property, current value,
   additional details).
2. Carry out the remedy with existing tools:
   - Set or assign a value of the conflict's property or relation → `solve_conflict`
     with value set to that value, or to the name/path of the object to assign
     (e.g. a task or processing unit). Create a missing object first with its owning tool.
   - Common fixes: "No hardware assigned" → `assign_hardware_automatically`;
     "Baud rate mismatch" → `set_io_function_block_property` (property_name="BaudRate");
     "Port not mappable" → `set_function_port_property` (property_name="IsMappable",
     value=true); "Model analysis required" → `analyze_models`; "Bus access not
     assigned" → `assign_bus_access`; "Bus containers outdated" → `generate_bus_containers`
     only if the user asked for BSC/container output.
3. If no tool can carry out the remedy, tell the user the remedy and that it must be done
   manually in ConfigurationDesk.

## Step 4 — Re-check
Call `get_conflicts_snapshot` again (or `check_conflicts` on older releases). Stop when
no conflict can be solved further; do not loop on the same conflict.
"""


@mcp.prompt(
    name="build_application",
    description="Single task: verify conflicts and build the real-time application, optionally downloading and starting it",
)
def build_application(
    download: str = "true",
    start: str = "true",
) -> str:
    return f"""\
# Build the Real-Time Application

Goal: compile the application into a real-time application (.rta) and optionally
download and start it.

{_ENSURE_RUNNING}

## Step 1 — Check for conflicts first
Call `check_conflicts`; resolve any reported issues (see the
`check_and_resolve_conflicts` prompt).

## Step 2 — Regenerate containers if the bus config changed
Call `generate_bus_containers` only if a bus configuration changed since the last
generate AND container/BSC output is required.

## Step 3 — Build
Call `build_application` with:
- download={download} → download to hardware (set false for offline builds).
- start={start} → start the application after download.
- unload=true → unload any previously loaded application first.
NOTE: `build_application` accepts ONLY download, start, and unload — there is no
build_model or target_architecture argument.

## Step 4 — Get the result
Call `get_build_result` to retrieve the build output directory (contains the .rta).
"""


@mcp.prompt(
    name="register_hardware",
    description="Single task: provide the hardware topology — register and scan a SCALEXIO/MicroAutoBox III/MicroLabBox II platform or import an .htfx file for a real-time application. A non-empty hardware topology is NOT necessary to generate bus simulation containers (BSC)",
)
def register_hardware(
    platform_type: str = "SCALEXIO",
    platform_ip: str = "192.000.000.1",
) -> str:
    return f"""\
# Register Hardware

Goal: provide the hardware topology that bus and I/O function blocks are assigned to.
NOTE: a hardware topology is required to build and download a real-time application
for SCALEXIO, MicroAutoBox III, or MicroLabBox II. It describes the components of a
specific hardware system, such as channel types and slot numbers.

GENERAL REMARK: a non-empty hardware topology — created for example by registering
and scanning hardware — is NOT necessary to generate bus simulation containers (BSC).
When BSC output is the only deliverable, skip this prompt entirely and use
`generate_bus_containers`. 

{_ENSURE_RUNNING}

## Choose an approach (ASK the user which applies)

### Option A — Register and scan a physical platform
Call `add_hardware_platform` with ip_addresses=["{platform_ip}"], platform_type="{platform_type}".
Valid types: "SCALEXIO", "MicroAutoBox III", "MicroLabBox II".
Returns the unique platform name used by later hardware operations. Scanning the
registered platform creates a matching hardware topology.

### Option B — Import a topology file
Call `import_hardware_topology` with path="C:/HW/topology.htfx".

## Verify / maintain
- `list_platforms` — confirm the registered hardware and its I/O boards.
- `refresh_platforms` — refresh platform information.
- `scan_hardware` with platform_name="..." — re-scan after boards changed.
"""


@mcp.prompt(
    name="add_io_function",
    description="Single task: add an analog/digital I/O function block (Voltage/PWM/Digital) from the I/O Functions Library and connect it to the model",
)
def add_io_function(
    function_type: str = "Voltage Out",
    block_name: str = "Voltage1",
    model_name: str = "plant_model",
) -> str:
    return f"""\
# Add an Analog/Digital I/O Function

Goal: add I/O Functions Library blocks (Voltage In/Out, PWM, Digital) to the signal
chain. This is for ELECTRICAL I/O — NOT for CAN/LIN/Ethernet buses (use bus tools
for those).

{_ENSURE_RUNNING}

## Step 1 — Discover available types
Call `list_io_function_block_types` to enumerate valid function_type_name values
(e.g. 'Voltage Out', 'Voltage In', 'PWM Out', 'Digital In').

## Step 2 — Add the function block
Call `add_io_function_block` with function_type_name="{function_type}", block_name="{block_name}".

## Step 3 — Connect it to the model
- Single pair: `connect_function_block_port_to_model_port` with function_block_name="{block_name}",
  function_block_port_name="Voltage", model_name="{model_name}", model_port_block_name="..."
  (use `list_model_port_blocks` for the exact model port block name; add
  model_port_name="..." from `list_model_ports` when block names are shared; if the
  name exists at several hierarchy levels, ask the user which path they mean).
- Bulk by name: `auto_connect_function_blocks_to_model_port_blocks`.

## Step 4 — Assign hardware resources
Call `assign_hardware_automatically` (all blocks) or `auto_assign_channel_set`
(per block), then `check_conflicts`.
"""


@mcp.prompt(
    name="assign_bus_hardware",
    description="Single task: connect a bus configuration to physical channels — create a CAN/LIN I/O function block, set its baud rate, assign bus access requests, and assign a hardware channel",
)
def assign_bus_hardware(
    bus_type: str = "CAN",
    baud_rate: str = "500000",
    function_block_name: str = "CAN_Channel1",
) -> str:
    return f"""\
# Assign Bus Hardware

Goal: link a bus configuration's access requests to a physical hardware channel.
This is the CAN/LIN/Ethernet path — for analog/digital I/O use the `add_io_function` prompt.

{_ENSURE_RUNNING}

## Prerequisite
- A bus configuration with assigned ECUs (see `create_bus_configuration`).
- Hardware present: `add_hardware_platform` / `import_hardware_topology`, or
  `add_processing_unit_application` for VEOS (then skip channel assignment).

## Step 1 — Inspect what needs hardware
Call `list_bus_access_requests` — each cluster/part generates one request to assign.

## Step 2 — Create the bus I/O function block
Call `create_io_function_block` with name="{function_block_name}", bus_type="{bus_type}".
Create ONE function block per physical bus channel (cluster).
(NOT `create_bus_configuration` — that creates the simulation setup, not hardware.)

## Step 3 — Set the baud rate
Call `set_io_function_block_property` with function_block_name="{function_block_name}",
property_name="BaudRate", value="{baud_rate}".
- CAN: 500000   - LIN: 19200   - CAN-FD: also set "DataPhaseBaudRate" to "2000000" or "4000000".
Use `list_io_function_block_properties` to discover all settable properties.

## Step 4 — Assign bus access requests
Call `assign_bus_access` with function_block_name="{function_block_name}"
(optionally scope with bus_config_name / cluster_name).

## Step 5 — Assign a hardware channel
- Automatic (recommended): `auto_assign_channel_set` with function_block_name="{function_block_name}".
- Manual: `list_assignable_channel_sets` then `assign_channel_set` with the chosen channel_set_index.
- All function blocks at once: `assign_hardware_automatically`.

## Verify
Call `check_conflicts` to confirm no hardware assignment conflicts remain.
"""


@mcp.prompt(
    name="configure_inspection_manipulation",
    description="Single task: set up the Inspection (monitor RX) and Manipulation (override TX) parts of a bus configuration, including the manipulation feature-node properties",
)
def configure_inspection_manipulation(
    bus_config_name: str = "CAN_Config",
) -> str:
    return f"""\
# Configure Inspection & Manipulation

Goal: go beyond restbus simulation — monitor received traffic (Inspection) and
override transmitted traffic (Manipulation).

{_ENSURE_RUNNING}

## Prerequisite
A bus configuration exists and a matrix is loaded (see `create_bus_configuration`).

## Inspection — monitor RX traffic
1. Assign ECUs to the Inspection part:
   `assign_ecu_to_bus_config` with bus_config_name="{bus_config_name}", ecu_xpath="//BusEcu", part="inspection".
2. Read received signal values:
   `add_feature_to_bus_element` with feature_name="BusISignalValueAccess",
   element_type="BusISignal", bus_config_name="{bus_config_name}".
3. Reception status (Inspection-specific feature name):
   `add_feature_to_bus_element` with feature_name="BusPduRxStatusInspection",
   element_xpath='/BusConfiguration[@Name="{bus_config_name}"]/BusConfigurationPartInspection//BusISignalIPdu'.

## Manipulation — override TX traffic
1. Assign ECUs to the Manipulation part:
   `assign_ecu_to_bus_config` with bus_config_name="{bus_config_name}", ecu_xpath="//BusEcu", part="manipulation".
2. Enable/disable TX PDUs at runtime:
   `add_feature_to_bus_element` with feature_name="BusPduEnableAccess",
   element_xpath='/BusConfiguration[@Name="{bus_config_name}"]/BusConfigurationPartManipulation//BusISignalIPdu[@Direction="TX"]'.
3. Configure manipulation feature-node values with `set_bus_config_element_property`:
   `Countdown start value`, `Feature switch`, `Overwrite value`, `Offset value`, manipulation `Length`.

## Matrix edits (when required)
If a step changes the communication matrix itself, use `set_matrix_element_property`
for PDU/signal `Length` or signal `Initial value`.

## Verify
Call `find_bus_config_elements` with xpath="//FunctionPort" to inspect the exposed ports.
The full feature catalog is in the `configurationdesk://reference/features` resource.
"""


@mcp.prompt(
    name="inspect_configuration",
    description="Single task (read-only): overview of the active application — status, configuration tree, and inventory of models, matrices, bus configs, and hardware",
)
def inspect_configuration() -> str:
    return f"""\
# Inspect the Configuration (read-only)

Goal: build a complete, read-only picture of the active application. Safe to run
at any time to understand the current state.

{_ENSURE_RUNNING}

## Status
Call `get_application_status` — project name, project root, and active application.

## Configuration tree
Call `list_configuration` — executable applications, processing unit applications, application processes, tasks, events.

## Inventory
- `list_applications` — applications in the project.
- `list_models` — loaded behavior models and analysis state.
- `list_matrices` — communication matrices, clusters, and ECUs.
- `list_bus_configurations` — bus configurations and their parts.
- `list_platforms` — registered hardware.
- `list_bus_access_requests` — requests awaiting hardware assignment.

## Drill down
- `find_matrix_elements` with an XPath (e.g. "//BusEcu") for matrix elements.
- `find_bus_config_elements` with an XPath (e.g. "//FunctionPort") for bus config elements.
See the `configurationdesk://reference/xpath` resource for ready-made patterns.
"""
