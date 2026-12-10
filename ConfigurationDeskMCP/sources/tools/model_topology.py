# -*- coding: utf-8 -*-
"""Model topology tools for ConfigurationDesk MCP Server."""

from typing import Annotated

from mcp.server.fastmcp import Context
from pydantic import BaseModel, Field, create_model

from sources.models.model_topology_inputs import (
    AddModelInput,
    AddModelPortBlockToSignalChainInput,
    AddModelToSignalChainInput,
    ConnectModelPortBlockToModelPortBlockInput,
    ConnectModelPortToModelPortInput,
    CreateApplicationProcessInput,
    ListModelConnectionsInput,
    ListModelPortBlocksInput,
    ListModelPortsInput,
    OptimizeApplicationProcessConfigurationInput,
    RemoveModelInput,
    ReplaceModelInput,
)
from sources.server.app import mcp
from sources.server.preconditions import with_preconditions
from sources.services import model_topology_service as svc

# Fallback used when the user does not decide whether a default task is wanted.
_DEFAULT_TASK_FALLBACK = True


class DefaultTaskChoice(BaseModel):
    """Elicitation schema for the 'Provide default task' decision."""

    provide_default_task: bool = Field(
        default=True,
        description=(
            "Yes: create the application process with a periodic default task "
            "(no behavior model needed). No: create a bare application process "
            "whose tasks will be provided by assigned model implementations, created and "
            "configured by Optimize Configuration command, or created manually."
        ),
    )


async def _resolve_provide_default_task(ctx: Context | None) -> bool:
    """Ask the user whether the new application process should provide a default task.

    Falls back to creating the default task when the client cannot elicit or the
    user declines/cancels.
    """
    if ctx is None:
        return _DEFAULT_TASK_FALLBACK
    try:
        result = await ctx.elicit(
            message=(
                "Should the new application process provide a default task "
                "(a periodic task with a resolved runnable function, required when "
                "working without a behavior model)? Answer No if model implementations "
                "are to be added to this application process, no default task should "
                "be created in that case."
            ),
            schema=DefaultTaskChoice,
        )
    except Exception:  # noqa: BLE001 - client may not support elicitation
        return _DEFAULT_TASK_FALLBACK
    if result.action == "accept":
        return result.data.provide_default_task
    return _DEFAULT_TASK_FALLBACK


async def _choose_processing_unit_application(ctx: Context | None, names: list[str]) -> str | None:
    """Ask the user which processing unit application hosts the new application process.

    Returns ``None`` when the client cannot elicit or the user declines/cancels.
    """
    return await _elicit_choice(
        ctx,
        "ProcessingUnitApplicationChoice",
        "processing_unit_application",
        names,
        "Processing unit application that hosts the new application process.",
        (
            "The executable application contains several processing unit applications "
            f"({', '.join(names)}). On which processing unit application should the new "
            "application process be created?"
        ),
    )


async def _choose_application_process(ctx: Context | None, names: list[str]) -> str | None:
    """Ask the user which existing application process receives the added models.

    Returns ``None`` when the client cannot elicit or the user declines/cancels.
    """
    return await _elicit_choice(
        ctx,
        "ApplicationProcessChoice",
        "application_process",
        names,
        "Existing application process that receives the added models.",
        (
            f"The application contains several application processes ({', '.join(names)}). "
            "To which application process should the models be added?"
        ),
    )


async def _elicit_choice(
    ctx: Context | None,
    schema_name: str,
    field_name: str,
    names: list[str],
    field_description: str,
    message: str,
) -> str | None:
    if ctx is None:
        return None
    schema = create_model(
        schema_name,
        **{
            field_name: (
                str,
                Field(
                    default=names[0],
                    description=field_description,
                    json_schema_extra={"enum": list(names)},
                ),
            )
        },
    )
    try:
        result = await ctx.elicit(message=message, schema=schema)
    except Exception:  # noqa: BLE001 - client may not support elicitation
        return None
    if result.action == "accept":
        return getattr(result.data, field_name)
    return None


@mcp.tool(
    name="add_model",
    description=(
        "Add one or more behavior model files to the active application and decide how they are "
        "assigned to application processes. "
        "SUPPORTED FORMATS: .slx/.mdl (Simulink), .sic (Simulink implementation container), "
        ".bsc (Bus simulation container), .fmu (Functional Mock-up Unit). A .bsc carries bus "
        "communication generated by the Bus Manager or the Ethernet Configuration Package; adding "
        "it implements that communication in a real-time application for SCALEXIO, MicroAutoBox "
        "III, or MicroLabBox II. "
        "ANALYSIS is decided per file: Simulink models are analyzed completely while being added "
        "(no separate `analyze_models` call needed); .sic/.bsc/.fmu files are not analyzed. "
        "APPLICATION PROCESS MODE (`application_process_mode`) — map the request literally: "
        "'per_model' (default) = one preconfigured application process per model, named after "
        "the model; 'none' = only add the models; 'existing' = add all models to an existing "
        "application process (`application_process` names it; omitted → the only one is used, "
        "or the user is asked when several exist); 'new_shared' = one new application process "
        "for all models with optimized configuration (`application_process` optionally names it). "
        "In mode 'existing', `optimize_configuration` (default true) runs Optimize Configuration "
        "on the target application process so the new runnable functions get tasks; it "
        "regroups that process's existing tasks. "
        "PROCESSING UNIT APPLICATION (modes 'per_model'/'new_shared'): none exists → one is "
        "created; exactly one → it is used; several → pass `processing_unit_application`, "
        "otherwise the user is asked. "
        "Model names come from the model file contents and can differ from the file names; use "
        "the returned `added` and `assignments`. "
        "NEXT: `add_model_to_signal_chain` → `auto_connect_function_blocks_to_model_port_blocks`."
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application")
async def add_model(ctx: Context, input: AddModelInput) -> str:
    return await svc.add_models(
        input.paths,
        input.application_process_mode,
        input.application_process,
        input.processing_unit_application,
        input.optimize_configuration,
        choose_application_process=lambda names: _choose_application_process(ctx, names),
        choose_processing_unit_application=lambda names: _choose_processing_unit_application(
            ctx, names
        ),
    )


@mcp.tool(
    name="replace_model",
    description=(
        "Replace an existing model with a new model file. "
        "Provide the path to the new model file and optionally the name of the model to replace."
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def replace_model(input: ReplaceModelInput) -> str:
    return await svc.replace_model(input.path, input.model_name, input.analyze)


@mcp.tool(
    name="remove_model",
    description="Remove a model from the project",
    annotations={
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def remove_model(input: RemoveModelInput) -> str:
    return await svc.remove_model(input.name)


@mcp.tool(
    name="analyze_models",
    description=(
        "Analyze all Simulink models in the project to detect their input/output ports and interfaces. "
        "Creates model port blocks in the signal chain that can be connected to bus function ports. "
        "Call after add_model and before auto_connect_function_blocks_to_model_port_blocks. "
        "Not needed for .sic/.bsc/.fmu files (already analyzed). May take time for large models."
    ),
    annotations={
        # Not read-only: analysis creates model port blocks in the signal chain.
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def analyze_models() -> str:
    return await svc.analyze_models()


@mcp.tool(
    name="create_application_process",
    description=(
        "Create an application process on a processing unit application of the executable "
        "application — the automation equivalent of the UI commands 'New → Application Process "
        "(Providing Default Task)' and plain 'New → Application Process'. "
        "DECISION RULE: pick this tool when the user asks to create an application process and does "
        "NOT mention a specific behavior model. For the model-driven case, use "
        "`create_preconfigured_application_process` instead. "
        "DEFAULT TASK (`provide_default_task`) — ALWAYS SEND THIS FLAG WHEN THE REQUEST OR THE "
        "CONVERSATION ALREADY STATES IT; omitting it makes the server prompt the user again for an "
        "answer that was already given. Map the wording literally: 'with default task', 'providing "
        "default task', 'with a periodic task', 'restbus without a model' → "
        "`provide_default_task=true`; 'without default task', 'no default task', 'bare application "
        "process' → `provide_default_task=false`. true sets the 'Provide default task' property so "
        "ConfigurationDesk auto-creates the periodic default task with a resolved runnable function "
        "(required when working WITHOUT a behavior model, e.g. pure restbus simulation). false "
        "creates a bare application process whose task must come from an assigned model "
        "implementation or be created manually. OMIT the flag ONLY when neither the request nor the "
        "conversation says anything about a default task; the server then asks the user and falls "
        "back to creating a default task if no answer arrives. "
        "MULTIPLE APPLICATION PROCESSES: when one request asks for several application processes, "
        "call this tool once per application process and carry that application process's own "
        "`name` and its own `provide_default_task` value into each call. "
        "ARGUMENTS: send `name`, `provide_default_task`, `bus_config_names`, and "
        "`processing_unit_application` as TOP-LEVEL arguments. A nested `{'input': {...}}` object "
        "is accepted for compatibility, but only the fields listed here are read — never invent a "
        "different wrapper. "
        "BUS CONFIG ASSIGNMENT (default = ALL): the new application process is automatically "
        "assigned to every existing bus configuration (sets 'ManuallyAssignedApplicationProcess'). "
        "Pass `bus_config_names` to scope the assignment to specific configurations, or pass an "
        "empty list `[]` to skip assignment entirely. "
        "PROCESSING UNIT APPLICATION: pass `processing_unit_application` when the user names the "
        "processing unit application that should host the application process. When it is omitted: "
        "if no processing unit application exists, one is created and used; if exactly one exists, "
        "that one is used; if several exist, the server asks the user which one to use — if no "
        "answer arrives, the call fails and the user must be asked, then call again with "
        "`processing_unit_application` set to the chosen name."
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application")
async def create_application_process(
    ctx: Context,
    name: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Optional name for the new application process (e.g. 'Restbus_ApplicationProcess'). "
                "Omit to keep the ConfigurationDesk default name."
            ),
        ),
    ] = None,
    provide_default_task: Annotated[
        bool | None,
        Field(
            default=None,
            description=(
                "Whether the new application process provides a default task. "
                "true = 'Provide default task' is enabled and ConfigurationDesk creates a periodic "
                "default task; false = bare application process without a default task. "
                "Send the value whenever the request or the conversation states it ('with default "
                "task' → true, 'without default task' → false). "
                "Omit / null ONLY when it was never stated: the user is then asked, and a default "
                "task is created if no answer is received."
            ),
        ),
    ] = None,
    bus_config_names: Annotated[
        list[str] | None,
        Field(
            default=None,
            description=(
                "Bus configurations the new application process should be assigned to. "
                "Default (omit / null) = assign to ALL existing bus configurations. "
                "Provide a list (e.g. ['CAN_BodyBus']) to scope the assignment, or pass an "
                "empty list `[]` to skip assignment entirely."
            ),
        ),
    ] = None,
    processing_unit_application: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Name of the processing unit application that hosts the new application process. "
                "Send it when the user names one. Omit to let the server decide: none exists → one "
                "is created; exactly one exists → it is used; several exist → the user is asked."
            ),
        ),
    ] = None,
    input: Annotated[
        CreateApplicationProcessInput | None,
        Field(
            default=None,
            description=(
                "Compatibility wrapper for hosts that nest arguments. Prefer the top-level "
                "`name`, `provide_default_task`, `bus_config_names`, and "
                "`processing_unit_application` arguments; values given here are used only when "
                "the matching top-level argument is omitted."
            ),
        ),
    ] = None,
) -> str:
    if input is not None:
        name = name if name is not None else input.name
        if provide_default_task is None:
            provide_default_task = input.provide_default_task
        if bus_config_names is None:
            bus_config_names = input.bus_config_names
        if processing_unit_application is None:
            processing_unit_application = input.processing_unit_application
    if processing_unit_application is None:
        processing_unit_application, error = await svc.select_processing_unit_application(
            lambda names: _choose_processing_unit_application(ctx, names)
        )
        if error is not None:
            return error
    if provide_default_task is None:
        provide_default_task = await _resolve_provide_default_task(ctx)
    return await svc.create_application_process(
        name, bus_config_names, provide_default_task, processing_unit_application
    )


@mcp.tool(
    name="optimize_application_process_configuration",
    description=(
        "Run ConfigurationDesk's 'Optimize Configuration' command on one or more existing "
        "application processes. It groups runnable functions into tasks based on their required "
        "cycle time (creating tasks when needed), orders the runnable functions within each task "
        "according to model connections and data flow, and sets task priorities based on the "
        "runnable function's priority restrictions, the task's sample times and the communication "
        "relationships between the models. Use it after model implementations were added to an "
        "application process or model communication changed. RECOMMEND it to the user whenever "
        "they report that connections between models were added or deleted, and run it after "
        "they confirm. "
        "It regroups and reprioritizes ALL tasks of each "
        "named application process, overwriting manual task configuration. All names must exist; "
        "when one is unknown, nothing is optimized."
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "application_process")
async def optimize_application_process_configuration(
    input: OptimizeApplicationProcessConfigurationInput,
) -> str:
    return await svc.optimize_application_process_configuration(input.application_processes)


@mcp.tool(
    name="list_models",
    description=(
        "List all models in the project with their names and file paths. "
        "Shows the model topology including which models are loaded and their analysis state. "
        "OWNER LOOKUP: when the user names a model port block or model port without its model, "
        "call this tool, then list_model_port_blocks for each model, and use the model that "
        "contains the model port block — do NOT ask the user which model contains it."
    ),
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def list_models() -> str:
    return await svc.list_models()


@mcp.tool(
    name="add_model_to_signal_chain",
    description=(
        "[SIGNAL CHAIN — BULK] DECISION RULE: pick this tool when the user asks to add a MODEL "
        "(not a specific port) to the signal chain — i.e. NO port name is mentioned. If a port "
        "name is given, use add_model_port_block_to_signal_chain instead. "
        "TRIGGER PHRASES: 'add model <name> to signal chain', 'add all ports of <model> to signal "
        "chain', 'expose model <name> in signal chain', 'enable all model port blocks of <model>'. "
        "WHAT IT DOES: sets IsInApplication=True on EVERY model port block belonging to the named "
        "model, exposing all of them in the logical signal chain so they can later be wired to "
        "function blocks (e.g. via auto_connect_function_blocks_to_model_port_blocks). A model port block is "
        "the graphical representation of the ConfigurationDesk model interface in the signal chain. "
        "INPUT: model_name only — do NOT pass a model port block name. "
        "DOES NOT: add behavior models (use add_model), create connections "
        "(use auto_connect_function_blocks_to_model_port_blocks), or remove model port blocks from the chain. "
        "PRECONDITION: the model must already be added (call add_model / analyze_models first)."
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def add_model_to_signal_chain(input: AddModelToSignalChainInput) -> str:
    return await svc.add_model_to_signal_chain(input.model_name)


@mcp.tool(
    name="add_model_port_block_to_signal_chain",
    description=(
        "[SIGNAL CHAIN — SELECTIVE] DECISION RULE: pick this tool whenever the user names a SPECIFIC "
        "model port block (e.g. 'Sine_t', 'Throttle_In') alongside its model. If no model port block "
        "name is given, use add_model_to_signal_chain (BULK) instead. "
        "TRIGGER PHRASES: 'add model port block <block> of model <model> to signal chain', "
        "'add port <port> of <model> to signal chain', 'add <port> from <model> to the signal chain', "
        "'enable model port block <block> of <model>'. "
        "WHAT IT DOES: sets IsInApplication=True on the SINGLE named model port block only; all "
        "other model port blocks of the model are unaffected. A model port block is the graphical "
        "representation of the ConfigurationDesk model interface in the signal chain and contains "
        "one or more model ports of the same data direction (data port block with data inports or "
        "data outports, runnable function block, configuration port block). "
        "INPUT: model_name AND port_block_name — if the exact port_block_name is unknown, call "
        "list_model_port_blocks first to discover the valid identifiers. If the model is not "
        "named, find it with list_models + list_model_port_blocks instead of asking the user. "
        "Model port blocks can be "
        "nested in subsystems; pass a hierarchy path (e.g. 'MyModel/Subsystem/Wavetable') to "
        "address one level exactly. AMBIGUITY: if the tool reports that the name exists at several "
        "hierarchy levels, ask the user which path they mean — never pick one yourself. "
        "DOES NOT: add behavior models (use add_model), create connections "
        "(use auto_connect_function_blocks_to_model_port_blocks), or affect other model port blocks of the same model. "
        "PRECONDITION: the model must already be added (call add_model / analyze_models first)."
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def add_model_port_block_to_signal_chain(input: AddModelPortBlockToSignalChainInput) -> str:
    return await svc.add_model_port_block_to_signal_chain(input.model_name, input.port_block_name)


@mcp.tool(
    name="list_model_port_blocks",
    description=(
        "[SIGNAL CHAIN — DISCOVERY] DECISION RULE: call this tool whenever a model port block name "
        "is required by another tool (e.g. add_model_port_block_to_signal_chain, "
        "connect_function_block_port_to_model_port) but the exact identifier is unknown or ambiguous. "
        "OWNER UNKNOWN: if the user did not name the model, call list_models and run this tool for "
        "each model; use the model whose `port_block_paths` contain the model port block — do NOT "
        "ask the user which model contains it. Ask only if several models contain it. "
        "TRIGGER PHRASES: 'list ports of <model>', 'what ports does <model> have', 'show model port "
        "blocks of <model>', or implicitly when the user names a port that may not exist. "
        "WHAT IT RETURNS: all model port blocks (data port blocks, runnable function "
        "blocks, configuration port blocks) of the given model in the active application, "
        "including blocks nested in subsystems. `port_blocks` holds the exact identifiers expected "
        "as `port_block_name` / `model_port_block_name` by other tools: the bare name when it is "
        "unique, otherwise the full hierarchy path (e.g. 'MyModel/Subsystem/Wavetable'); "
        "`port_block_paths` holds every block's full path. `ambiguous_names` lists names that occur "
        "at several hierarchy levels — when the user refers to such a name, ask the user which path "
        "they mean instead of choosing one. "
        "Read-only — does not modify the signal chain or the model."
    ),
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def list_model_port_blocks(input: ListModelPortBlocksInput) -> str:
    return await svc.list_model_port_blocks(input.model_name)


@mcp.tool(
    name="list_model_ports",
    description=(
        "[SIGNAL CHAIN — DISCOVERY] DECISION RULE: pick this tool when the user asks about the "
        "PORTS THEMSELVES — their direction, data type, or width. If the user needs the names of "
        "the BLOCKS (for add_model_port_block_to_signal_chain or "
        "connect_function_block_port_to_model_port), use list_model_port_blocks instead. "
        "TRIGGER PHRASES: 'what data type is port <x>', 'show the inports/outports of <model>', "
        "'how wide is model port <x>', 'list the model ports inside <block>'. "
        "WHAT IT RETURNS: one entry per model port — the individual data inport, data outport, "
        "runnable function port, or configuration port CONTAINED IN a model port block — with its "
        "owning port_block_name, port_block_path (hierarchy path, distinguishes same-named blocks "
        "in different subsystems) and the read-only properties ConfigurationDesk exposes: port_type "
        "(ConfigurationDesk's raw PortType value, e.g. 2 = data inport, 3 = data outport), "
        "data_type (e.g. Int8), data_width (vector size; 1 = scalar), signal_id, "
        "description, unit, and variable_size. Properties that do not apply to a port type are "
        "omitted. `ports` lists the direct children of each model port block; `leaf_ports` lists "
        "every model port including ports nested in port groups (structured ports, bus hierarchies "
        "of bus simulation containers) with its `port_path` inside the model port block — pass "
        "that value as "
        "source_port_path / target_port_path to connect_model_port_to_model_port. `leaf_ports` is "
        "paginated: call again with offset = leaf_ports_page.next_offset for later pages. "
        "INPUT: model_name, plus optional port_block_name (bare name or hierarchy path) to restrict "
        "the listing to the matching block(s). "
        "DOES NOT: return block names usable as port_block_name (use list_model_port_blocks), and "
        "cannot change these properties — they are read-only in ConfigurationDesk and can only be "
        "changed in the behavior model. "
        "Read-only — does not modify the signal chain or the model."
    ),
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def list_model_ports(input: ListModelPortsInput) -> str:
    return await svc.list_model_ports(
        input.model_name, input.port_block_name, input.offset, input.limit
    )


@mcp.tool(
    name="list_model_connections",
    description=(
        "[SIGNAL CHAIN — DISCOVERY] DECISION RULE: use this tool to inspect existing mappings "
        "between model ports. To inspect port properties instead, use list_model_ports. "
        "TRIGGER PHRASES: 'which models send data to Plant?', 'where does Plant send data?', "
        "'show the connections between Plant and Controller'. "
        "INPUT: omit model_name for all mappings, or name a model and optionally other_model_name "
        "for a pair. Relative to model_name, 'incoming' finds senders and 'outgoing' finds receivers. "
        "WHAT IT RETURNS: connections, one per pair of connected model port blocks, each with "
        "name (e.g. 'Model port block A1 of model A sends data to model port block B1 of "
        "model B'), source and target (model, model port block, and its hierarchy path), type, "
        "and port_mappings listing the mapped ports by source_port_path and target_port_path. "
        "The source is the end that is a data outport; data flows from source to target. "
        "HOW TO ANSWER: always state the direction, from source to target. For the connections "
        "of one model or between two models, list each connection's name. For connections of "
        "all models, state only which model sends data to which, once per sending and "
        "receiving model (e.g. 'Model A sends data to model B'); if data flows both ways, "
        "give both directions. For questions about which models are connected to a model, send "
        "data to it, or receive data from it, answer with one sentence per model in the same "
        "form. Without "
        "model_name, every connection is returned: its source model sends data and its target "
        "model receives data. "
        "Pass next_offset as offset for the next page. Read-only — does not create connections."
    ),
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application")
async def list_model_connections(input: ListModelConnectionsInput) -> str:
    return await svc.list_model_connections(
        input.model_name, input.other_model_name, input.direction, input.offset, input.limit
    )


@mcp.tool(
    name="connect_model_port_to_model_port",
    description=(
        "[SIGNAL CHAIN — MODEL COMMUNICATION] DECISION RULE: pick this tool when the user asks to "
        "connect (map) one specific MODEL port to another specific MODEL port, e.g. 'connect port X "
        "of block A in model M1 to port Y of block B in model M2'. For a function block port "
        "(I/O or bus function) to a model port, use connect_function_block_port_to_model_port. "
        "WHAT IT DOES: creates one mapping line exactly like drawing it manually in "
        "ConfigurationDesk; ConfigurationDesk itself applies its model port mapping rules. "
        "Model port blocks that are not yet in the signal chain are added to it by "
        "ConfigurationDesk (reported in blocks_added_to_signal_chain). "
        "RESULT STATES: status='compatible' — link created without conflicts; status='warning' — "
        "link created, `warnings` lists every conflict that appeared with it in the wording of the "
        "ConfigurationDesk Conflicts Viewer (e.g. 'Model port mapping: Invalid connection between "
        "data port blocks of same model'); status='unknown' — link created, but its conflicts "
        "could not be read (`conflicts_read_error`, `note`): do NOT repeat the connection, call "
        "check_conflicts instead; success=false with status='error' and error_code "
        "MAPPING_REFUSED — ConfigurationDesk refused the mapping and no link was created; "
        "`configurationdesk_message` holds ConfigurationDesk's message unchanged. Report warnings "
        "and errors to the user verbatim and do NOT retry a refused pair. "
        "SUPPRESSED CONFLICTS: like the Conflicts Viewer and check_conflicts, the tool reports only "
        "the conflicts ConfigurationDesk generates. Conflicts suppressed in the ConfigurationDesk "
        "options (by default 'Mismatching data type') are not reported; clear \"Suppress the "
        "'Mismatching data type' conflict\" in Options → Configuration → Conflict settings to have "
        "it reported. "
        "INPUT: for each side the model name, the model port block (bare name or hierarchy path) "
        "and the port path inside the model port block ('Port' or 'Group/.../Port' for ports "
        "nested in port groups). Discover names with list_model_port_blocks and port paths with "
        "list_model_ports (`leaf_ports[].port_path`). If a model name is not given, find it with "
        "list_models + list_model_port_blocks instead of asking the user. AMBIGUITY: if a model "
        "port block name exists at several hierarchy levels, the tool returns AMBIGUOUS_TARGET — "
        "ask the user which path they mean. "
        "PRECONDITION: both models are added and their model port blocks are visible."
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def connect_model_port_to_model_port(input: ConnectModelPortToModelPortInput) -> str:
    return await svc.connect_model_port_to_model_port(
        input.source_model_name,
        input.source_port_block_name,
        input.source_port_path,
        input.target_model_name,
        input.target_port_block_name,
        input.target_port_path,
    )


@mcp.tool(
    name="connect_model_port_block_to_model_port_block",
    description=(
        "[SIGNAL CHAIN — MODEL COMMUNICATION, BY NAME] DECISION RULE: pick this tool when the user "
        "asks to connect a whole MODEL PORT BLOCK or a PORT GROUP inside one to another model port "
        "block or port group, e.g. 'connect block A of model M1 to block B of model M2' or 'connect "
        "bus SineWaveBus1 of A to SineWaveBus1 of B'. For one single port to one single port, use "
        "connect_model_port_to_model_port. "
        "WHAT IT DOES: the same as dragging one model port block's or port group's connector "
        "square onto another in ConfigurationDesk: ConfigurationDesk pairs the ports by name (also "
        "in nested port groups) and maps outports to inports; the order of the two sides does not "
        "matter. Pairs "
        "are connected regardless of data type or width (mismatches become warnings). Inports that "
        "already have a source are skipped and keep their link; outports keep their links and can "
        "get additional ones. Repeating the call creates nothing new. "
        "RESULT STATES: status='compatible' — links created without conflicts; status='warning' — "
        "links created, each entry of `links` lists its `warnings` in the wording of the "
        "ConfigurationDesk Conflicts Viewer (e.g. 'Model port mapping: Mismatching data width'); a "
        "warning with ambiguous_attribution=true matches several links with the same port name; "
        "status='nothing_connected' — no ports with "
        "matching names were unconnected, nothing changed; status='unknown' — links created, but "
        "their conflicts could not be read: do NOT repeat the operation, call check_conflicts. "
        "`unconnected_ports` lists every port of both sides that got no new link, with "
        "`already_connected`. If ConfigurationDesk also created links that do not run between the "
        "two sides, they are listed in `other_links` (`first_port`, `second_port`, `warnings`) and "
        "count for the status; report them to the user as well. Report warnings to the user "
        "verbatim. "
        "SUPPRESSED CONFLICTS: conflicts suppressed in the ConfigurationDesk options (by default "
        "'Mismatching data type') are not reported, as in the Conflicts Viewer and check_conflicts. "
        "INPUT: for each side the model name, the model port block (bare name or hierarchy path), "
        "an optional group path inside the model port block (empty = whole model port block; a "
        "single port is not allowed), and an optional direction ('inport'/'outport') that is only "
        "needed when several model port blocks with the same name exist at the same level. If a "
        "model name is not given, find it with list_models + list_model_port_blocks instead of "
        "asking the user. AMBIGUITY: if the tool returns AMBIGUOUS_TARGET, ask the user which "
        "model port block is meant — never pick one yourself. "
        "PRECONDITION: both models are added and their model port blocks are visible."
    ),
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
@with_preconditions("connection", "project", "application", "model")
async def connect_model_port_block_to_model_port_block(
    input: ConnectModelPortBlockToModelPortBlockInput,
) -> str:
    return await svc.connect_model_port_block_to_model_port_block(
        input.source_model_name,
        input.source_port_block_name,
        input.source_group_path,
        input.source_port_block_direction,
        input.target_model_name,
        input.target_port_block_name,
        input.target_group_path,
        input.target_port_block_direction,
    )
