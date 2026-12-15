# Changelog

All notable changes to this project are documented in this file.

## [0.2.0] - 2026-12-11

### Added

- Model-to-model connections: `connect_model_port_to_model_port` maps a single
  model port to another model port, and
  `connect_model_port_block_to_model_port_block` maps all name-matching ports of
  two model port blocks or port groups. Both report ConfigurationDesk conflicts
  as warnings and report refused mappings as `MAPPING_REFUSED`.
- `list_model_port_blocks` lists model port blocks, including blocks nested in
  subsystems, with their hierarchy paths and ambiguous names.
- `list_model_ports` returns `leaf_ports`, a paginated list of ports nested in
  port groups.
- `replace_communication_matrix_assignment` replaces the matrix assigned to a
  bus configuration with another loaded matrix. It verifies the result against
  source metadata and can override additional replacing conditions for one
  call.
- `optimize_application_process_configuration` runs Optimize Configuration on
  named application processes. The server instructions recommend it after model
  communication changes.
- `add_model` accepts several model files and an `application_process_mode`
  (`per_model`, `none`, `existing`, or `new_shared`) that controls how models
  are assigned to application processes. Simulink models are analyzed
  automatically.
- `create_application_process` accepts `provide_default_task` and the target
  `processing_unit_application`. If `provide_default_task` is omitted, the tool
  asks the user. If `processing_unit_application` is omitted, the tool creates
  one, uses the only one, or asks the user to choose.
- `connect_function_block_port_to_model_port` accepts an optional
  `model_port_name` to select a specific port inside the model port block.
- `COM_OBSERVATION_TIMEOUT_MS` setting (default 5000 ms) for short status,
  listing, and readiness observations. It's independent of `COM_TIMEOUT_MS`,
  which `check_conflicts` uses for slow conflict exports.
- FMU (`.fmu`) model files are documented as a supported model format.
- Support section in the README.

### Changed

- **Breaking:** Tools and prompts were renamed to use the model port block
  terminology:
  - `add_model_port_to_signal_chain` → `add_model_port_block_to_signal_chain`
  - `auto_connect_matching_io_function_blocks_to_model_ports` →
    `auto_connect_function_blocks_to_model_port_blocks`
  - prompt `connect_model_ports` → `connect_model_port_blocks`
- **Breaking:** `add_application_processing_unit` was replaced by
  `add_processing_unit_application` in the Application Management domain.
- **Breaking:** The `connect_function_block_port_to_model_port` parameter that
  names the model port block is now `model_port_block_name`.
- Tools that take a model port block accept a bare name or a hierarchy path. If
  a bare name matches blocks at several hierarchy levels, the tool returns
  `AMBIGUOUS_TARGET`.
- The agent looks up the model that contains a named model port block instead
  of asking the user.
- `auto_connect_function_blocks_to_model_port_blocks` no longer requires an
  existing application process.
- The server now exposes 82 tools. Tool, prompt, and resource descriptions were
  corrected for processing unit applications, VEOS, bus simulation containers,
  and SIC models.
- `mcp` dependency raised to `>=1.30.0,<3` and setuptools build requirement to
  `>=84.1.0`. Development, build, and GitHub Actions dependencies were updated.
- `validate-release.ps1` checks that dependencies resolve with `uv lock` rather
  than `uv lock --locked`.

### Removed

- Code paths that relied on the removed `create_empty_hardware_topology` COM
  method.

### Fixed

- Warnings emitted during deterministic test runs.

## [0.1.0] - 2026-08-26

### Added

- First versioned GitHub Release of the ConfigurationDesk MCP Server source.
- Windows x64 `configurationdesk-mcp.exe` release with checksum verification.
- Deterministic tests that do not require ConfigurationDesk to be installed.
