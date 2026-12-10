# Model Topology Tools

**Domain:** Behavior models, application processes, and signal-chain ports

Use this domain to add supported behavior-model files, inspect their ports, make
ports available for connection, and create application processes.

## Tool Contract

| Tool | Purpose | Safety notes |
|---|---|---|
| `add_model` | Add one or more supported model files to the active application and assign them to application processes. | `application_process_mode`: `per_model` (default) creates one preconfigured application process per model; `none` creates none; `existing` adds the models to an existing application process (asks when several exist) and by default runs Optimize Configuration on it, which regroups its tasks; `new_shared` creates one optimized application process for all models. Simulink models are analyzed automatically. With several processing unit applications, pass `processing_unit_application` or answer the prompt. |
| `replace_model` | Replace an existing model with another file. | Destructive because it changes the active model topology. |
| `remove_model` | Remove a model from the project. | Destructive; related connections can be removed. |
| `analyze_models` | Analyze loaded models and prepare their public interfaces. | May take time for large models. |
| `create_application_process` | Create an application process, with or without a default periodic task. | Requires a processing unit application. Send `provide_default_task` whenever the request states it; it is only elicited from the user when omitted, and falls back to `true` when unanswered. Call once per application process when several are requested. |
| `optimize_application_process_configuration` | Run Optimize Configuration on one or more named application processes. | Destructive to manual task setup: regroups runnable functions into tasks by cycle time, orders them by model connections and data flow, and sets task priorities. Nothing is optimized when a name is unknown. |
| `list_models` | List loaded models and file paths. | Read-only. |
| `add_model_to_signal_chain` | Make all model port blocks of one model available for connection. | Use for bulk exposure. |
| `add_model_port_block_to_signal_chain` | Make one named model port block available. | Use `list_model_port_blocks` first when the name is unknown. Rejects names that exist at several hierarchy levels. |
| `list_model_port_blocks` | List available model port blocks, including blocks in subsystems, with their hierarchy paths. | Read-only. |
| `list_model_ports` | List the model ports inside the model port blocks, with their read-only properties. | Read-only; pass `port_block_name` (name or hierarchy path) to scope to matching blocks. `leaf_ports` (paginated with `offset`/`limit`) also lists ports nested in port groups. |
| `list_model_connections` | Inspect existing model-to-model port mappings for all models, one model, or a pair. | Read-only; filter by direction relative to `model_name`. Returns one connection per pair of connected model port blocks, with the mapped ports; use `offset` and `limit` to page through `connections`. |
| `connect_model_port_to_model_port` | Map one model port to another model port (model communication), like drawing the mapping line manually. | ConfigurationDesk applies its mapping rules; refused mappings create no link. Not idempotent: a second identical call is refused. |
| `connect_model_port_block_to_model_port_block` | Map all name-matching ports of two model port blocks or port groups, like dragging one connector square onto another. | ConfigurationDesk pairs the ports by name; existing links stay. Idempotent: a repeated call creates nothing. |

## Typical Workflow

1. Call `add_model` with one or more supported model file paths and the
   application process mode the request asks for.
2. Call `analyze_models` only when a Simulink model changed after it was added.
3. Call `list_models` and `list_model_port_blocks` to discover available names.
4. Use `add_model_to_signal_chain` for all model port blocks or
   `add_model_port_block_to_signal_chain` for a selected one.
5. Create an application process and connect function ports to model ports.
6. After connections between models are added or deleted, the AI recommends
   `optimize_application_process_configuration` for the affected application
   processes and runs it once the user confirms.
7. Call `check_conflicts` before building.

## Bulk and Selective Exposure

| Need | Tool |
|---|---|
| All model port blocks from one model | `add_model_to_signal_chain` |
| One named model port block | `add_model_port_block_to_signal_chain` |
| Discover exact model port block names | `list_model_port_blocks` |
| Inspect port direction, data type, or width | `list_model_ports` |
| Inspect existing model-to-model mappings and data direction | `list_model_connections` |
| Connect one model port to another model port | `connect_model_port_to_model_port` |
| Connect one model port block or port group to another model port block or port group | `connect_model_port_block_to_model_port_block` |

## Model Port Blocks and Model Ports

A model port block is the graphical representation of the ConfigurationDesk
model interface in the signal chain. Each block contains one or more model
ports of the same data direction: data inports, data outports, runnable
function ports, or configuration ports.

Use `list_model_port_blocks` when another tool needs a block name. Use
`list_model_ports` to inspect the ports themselves. Model port and model port
block properties are read-only in ConfigurationDesk; except for the names of
unresolved blocks created via function blocks, they can only be changed in the
behavior model.

Model ports can be nested in port groups inside a model port block, for example
the bus hierarchy of a bus simulation container
(`Restbus_BusConfiguration_Out/In/Simulated ECUs/.../CanBodyCommController Enable`).
`list_model_ports` returns two lists:

- `ports` and `count`: the direct children of each model port block (unchanged
  behavior; a port group appears as one entry without port properties).
- `leaf_ports`: every model port at any depth, with `port_path` (the path inside
  its model port block, e.g. `Group1/Group2/Speed`), `port_block_path`, and
  `full_path`.
  `leaf_ports` is paginated; `leaf_ports_page` holds `total_count`,
  `returned_count`, `offset`, `limit`, and `next_offset`.

## Listing Model Port Connections

Models are connected through their model port blocks, so
`list_model_connections` returns one entry in `connections` per pair of
connected model port blocks. Each entry includes:

| Field | Content |
|---|---|
| `name` | The connection in words, for example `Model port block RefIPdu of model Plant sends data to model port block RefIPdu of model Controller` |
| `source`, `target` | Model name, model port block name, and hierarchy path of the sending and receiving model port block; the paths distinguish blocks of the same name |
| `type` | `model_port_mapping` |
| `port_mappings` | The mapped ports, each with `source_port_path` and `target_port_path`: the port's path inside the source and target model port block |

Omit `model_name` to list all connections. Specify it to list connections
involving that model, and optionally `other_model_name` to restrict the other
endpoint. `direction="incoming"` finds connections sending data to
`model_name`; `"outgoing"` finds connections sending data from it. The data
direction is inferred from the port types: a data outport sends to a data
inport. Connections to I/O function blocks and other non-model objects are not
included.

The tool description tells the calling assistant to always state the direction
and which level to answer at: each connection's `name` for one model or a pair
of models, and which model sends data to which for all models and for questions
about which models are connected to, send data to, or receive data from a model.

To read the next page of `connections`, pass `next_offset` as `offset`.

## Connecting Model Ports to Model Ports

`connect_model_port_to_model_port` creates one mapping line between two model
ports, for example `SenderModel / Data Outport1 / data1` to
`ReceiverModel / Data Inport1 / data1`. Each side is given as model name, model port
block (bare name or hierarchy path), and `port_path` from `leaf_ports`.

The tool calls ConfigurationDesk's `ConnectObjects`, which applies the
ConfigurationDesk mapping rules itself. The server does not implement any
mapping rules. The result matches what happens when the mapping line is dropped
in the UI:

| Result | Meaning |
|---|---|
| `status: "compatible"` | The link was created and no conflict appeared with it. |
| `status: "warning"` | The link was created. `warnings` lists every conflict that appeared with it, with `message` in the wording of the Conflicts Viewer (e.g. `Model port mapping: Invalid connection between data port blocks of same model`) and the `effect` ConfigurationDesk reports (e.g. `Generate no code`). |
| `status: "unknown"` | The link was created, but the conflict export after connecting failed, so its conflicts could not be read. `success` is `true`; `verified` reports as usual whether the link was confirmed. `conflicts_read_error` holds the error and `note` says so. Do not repeat the connection; call `check_conflicts` to inspect the conflicts. |
| `success: false`, `status: "error"`, `error_code: "MAPPING_REFUSED"` | ConfigurationDesk refused the mapping (e.g. inport to inport, a duplicate mapping line, or a second source on a connected inport). No link was created. `configurationdesk_message` holds ConfigurationDesk's message unchanged. |

ConfigurationDesk adds model port blocks that are not yet in the signal chain
when it connects their ports; the tool lists them in
`blocks_added_to_signal_chain`. The texts come from the conflict export
(`ExportConflictsToXML`), the same source as `check_conflicts`.

### Suppressed conflicts

Like the Conflicts Viewer and `check_conflicts`, the tool reports only the
conflicts that ConfigurationDesk generates. Conflicts suppressed in the
ConfigurationDesk options are not generated and therefore not reported.

By default, ConfigurationDesk suppresses the "Mismatching data type" conflict.
A mapping such as UInt32 → Int32 therefore returns `status: "compatible"`.
To have the conflict reported, clear **Suppress the 'Mismatching data type'
conflict** in **Options → Configuration → Conflict settings**. The conflict then
appears in the Conflicts Viewer, in `check_conflicts`, and as a warning of this
tool.

## Connecting Model Port Blocks and Port Groups

`connect_model_port_block_to_model_port_block` does what dragging one model port
block's or port group's connector square (parent port) onto another does in the
ConfigurationDesk UI. Each side is a model port block, given as model name and
model port block name or hierarchy path, optionally narrowed to a port group
inside it with `group_path` (for example `StrucPort/SineWaveBus1`). A single
port is not a valid side; use `connect_model_port_to_model_port` for that.

The tool calls ConfigurationDesk's `ConnectObjectsAutomatically`. ConfigurationDesk
pairs the ports, the server does not:

- Ports are paired by name, also in nested port groups, not by position. Outports
  are mapped to inports; the order of the two sides does not matter.
- Every name-matching pair is connected regardless of data type or width;
  mismatches appear as warnings on the created links.
- Inports that already have a source are skipped and keep their link. Outports
  keep their links and can get additional ones.
- A repeated call creates nothing new. If no names match, nothing is connected.

| Result | Meaning |
|---|---|
| `status: "compatible"` | Links were created and no conflict appeared with them. |
| `status: "warning"` | Links were created; each entry of `links` lists its `warnings` in the wording of the Conflicts Viewer (e.g. `Model port mapping: Mismatching data width`). |
| `status: "nothing_connected"` | No unconnected ports with matching names were found; nothing changed. |
| `status: "unknown"` | Links were created, but their conflicts could not be read (`conflicts_read_error`, `note`). Do not repeat the operation; call `check_conflicts`. |

The result lists every created link (`source_port`, `target_port`, `warnings`),
every port of both sides that got no new link (`unconnected_ports`, with
`already_connected` for ports that had a link before), and the model port blocks
ConfigurationDesk added to the signal chain. `source_port` and `target_port`
refer to the two sides of the call, not to the data direction.

If ConfigurationDesk creates links that do not run between the two sides, the
result lists them in `other_links` (`first_port`, `second_port`, `warnings`,
with `other_link_count` and `other_links_note`) instead of hiding them; they
exist in the project and count for `status`.

Conflicts are matched to the new links by port name. If a conflict's port name
belongs to several new links (the same port name in different port groups), the
warning is attached to each of them with `ambiguous_attribution: true`. Conflicts
suppressed in the ConfigurationDesk options are not reported (see
[Suppressed conflicts](#suppressed-conflicts)).

## Hierarchy and Ambiguous Names

The model topology is hierarchical: model port blocks can sit at the model's
root level or inside subsystems, so the same block name can occur at several
hierarchy levels (for example `demosmd_io/Wavetable` and
`demosmd_io/Subsystem/Wavetable`). The model topology tools search every level:

- `list_model_port_blocks` returns each block's full path in
  `port_block_paths`. Names that occur at several levels are listed under
  `ambiguous_names`, and `port_blocks` uses their full paths as identifiers.
- When a request names a model port block without its model, the agent calls
  `list_models` and then `list_model_port_blocks` for each model, and uses the
  model that contains the model port block. It asks the user only when several
  models or hierarchy levels contain the name.
- Tools that take a model port block name accept a bare name or a hierarchy
  path. The path can be relative to the model (`Subsystem/Wavetable`) or
  prefixed with the model name (`demosmd_io/Wavetable` addresses the
  root-level block).
- If a bare name matches blocks at several hierarchy levels,
  `add_model_port_block_to_signal_chain`,
  `connect_function_block_port_to_model_port`,
  `connect_model_port_to_model_port`, and
  `connect_model_port_block_to_model_port_block` change nothing and return
  `AMBIGUOUS_TARGET`. The agent must ask the user which path is meant and must
  not pick one itself.
- Model port blocks with the same name at the same hierarchy level (for example
  the inport and outport model port blocks of an FMU) are told apart by the
  `port_path` passed to `connect_model_port_to_model_port`. For
  `connect_model_port_block_to_model_port_block`, pass
  `source_port_block_direction` / `target_port_block_direction` (`inport` or
  `outport`); without it the tool returns `AMBIGUOUS_TARGET` with the candidates
  and their directions.

## Related Guides

- [Bus Access](bus-access-mcp-tools.md)
- [Application Configuration](application-configuration-mcp-tools.md)
- [Prompt Examples](../prompts/README.md)
