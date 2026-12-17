# Documentation Rules

## User-Facing Changes Must Be Documented in `README.md`

Any code, configuration, translation, or manifest change that alters anything a user experiences while installing, configuring, or using the **System 1 & 2 Dual AI** integration **must** be documented in `README.md` as part of the same change before committing or pushing to `dev` or `main`.

### What Requires a `README.md` Update

Update `README.md` whenever a change affects any of the following:

- **Features & Capabilities:** New or modified capabilities (e.g., supported providers, model routing, tool/MCP behavior, script parameter handling, weather/sensor queries, light attributes, media player or climate controls).
- **Supported Domains & Actions:** Changes to `VALID_DOMAINS`, `ACTION_SERVICE_MAP`, or how `Full`, `Compact`, and `Minimal (State-aware)` granularity modes generate choices.
- **Configuration & Options UI:** Any added, removed, renamed, or reworded fields, defaults, validation rules, or steps in `config_flow.py`, `strings.json`, or `translations/en.json` (including prompt placeholders such as `{room}`, `{device}`, `{time}`).
- **Installation, Prerequisites & Removal:** Changes to HACS/manual installation steps, Home Assistant version or dependency requirements, or integration removal/reauth flows.
- **User-Visible Behavior & Error Messages:** Changes to spoken replies, fallback behavior, security defaults (`exposed_only`), 255-option prioritization/caps, or troubleshooting steps/log messages.
- **Roadmap Status:** Update the **Features In Progress** section in `README.md` whenever a listed item is completed, changed, or newly planned.

## UI Strings & Translations Parity

- Whenever user-facing config/options labels, descriptions, or error messages change in `custom_components/system_1_2_dual_ai/config_flow.py`, update both:
  - `custom_components/system_1_2_dual_ai/strings.json`
  - `custom_components/system_1_2_dual_ai/translations/en.json`
- Both files must remain valid JSON and stay in sync so `hassfest` validation passes.

## Code Comments & Docstrings

- Update affected module, class, function, and method docstrings whenever behavior or parameters change.
- Preserve existing unrelated comments and docstrings.

## Home Assistant Documentation Standards (Silver+)

Keep `README.md` aligned with Home Assistant Integration Quality Scale expectations:
- High-level overview of what the integration does and how it works.
- Step-by-step installation and removal instructions.
- Clear explanation of all installation and configuration/options parameters, defaults, and security implications.
- Clear troubleshooting guidance for common user-facing errors.
