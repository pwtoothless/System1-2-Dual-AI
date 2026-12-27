# Repository Guidelines

## Core Rules

- **Code & Formatting:** All code in this repository is written in Python or YAML (plus JSON for Home Assistant manifests, strings, and translations). Follow PEP 8, Home Assistant conventions, and the detailed formatting standards in [`.agents/rules/coding-style.md`](.agents/rules/coding-style.md).
- **User-Facing Documentation:** Any code, config flow, or behavior change that affects what a user experiences while installing, configuring, or using the integration **must** be documented in [`README.md`](README.md) (and mirrored in `strings.json` / `translations/en.json` when UI text changes). See [`.agents/rules/documenting.md`](.agents/rules/documenting.md).
- **Testing & Pre-Push Gate:** All unit tests must be updated for new/changed behavior and executed with `python -m unittest discover -s tests -v` (all passing) before any push to `dev` or `main`. See [`.agents/rules/testing.md`](.agents/rules/testing.md).
- **Dependencies:** All runtime dependencies must be declared in `custom_components/system_1_2_dual_ai/manifest.json` (`requirements`) and, if used locally or in CI, listed in `requirements.txt` and installed before running.

## Home Assistant Silver+ Integration Standards

All integration code in `custom_components/system_1_2_dual_ai/` should uphold Home Assistant Integration Quality Scale **Bronze** and **Silver** (or higher) standards:

- **Lifecycle & Unloading (`config-entry-unloading`, `runtime-data`):**
  - Support clean setup (`async_setup_entry`), option reloads (`add_update_listener`), and platform unloading (`async_unload_entry`) without requiring a Home Assistant restart.
  - Prefer storing runtime objects/coordinators/clients on `ConfigEntry.runtime_data` rather than ad-hoc `hass.data` dictionaries.
- **Entity Standards (`entity-unique-id`, `has-entity-name`, `parallel-updates`, `entity-unavailable`):**
  - Assign stable `_attr_unique_id` values and set `_attr_has_entity_name = True` on all entities.
  - Define `PARALLEL_UPDATES` appropriately on entity platforms to control concurrent execution.
  - Reflect backend connectivity/availability accurately so entities report unavailable when a required service or dependency cannot be reached.
- **Config Flow, Options & Reauth (`config-flow`, `reauthentication-flow`):**
  - Provide complete UI-based configuration and options flows with clear field validation and localized error keys in `strings.json` and `translations/en.json`.
  - Implement a reauthentication flow (`async_step_reauth`) when invalid or expired API credentials are detected so users can repair credentials without deleting the integration.
- **Async I/O, Error Handling & Security (`action-exceptions`, `log-when-unavailable`):**
  - Use non-blocking `async`/`await` I/O exclusively (`async_get_clientsession` with explicit timeouts); never block the Home Assistant event loop.
  - Handle service/tool/API failures gracefully, raising `HomeAssistantError` / `ServiceValidationError` where Home Assistant expects exceptions and returning clear user-facing Assist responses.
  - Emit concise, non-spammy logs via `_LOGGER` (never log API keys or sensitive tokens, and avoid repeating identical error logs on every turn when a service remains unavailable).
  - Enforce security boundaries strictly (e.g., default `exposed_only = True` and validating System 1's selected `(action, entity_id)` against the offered choices before executing any service call).
- **Manifest, Ownership & Validation (`integration-owner`, `dependency-transparency`, `brands`):**
  - Keep `manifest.json` (`domain`, `name`, `codeowners`, `dependencies`, `documentation`, `issue_tracker`, `iot_class`, `integration_type`, `version`), `hacs.json`, and `brand/` assets valid for **HACS** and **hassfest** CI checks.
- **Documentation & Test Coverage (`docs-*`, `config-flow-test-coverage`, `test-coverage`):**
  - Maintain complete user documentation in `README.md` (overview, installation, removal, all config/options parameters, and troubleshooting) and comprehensive unit tests covering config/options flows, setup/unload, routing/tool loops, and failure paths.
