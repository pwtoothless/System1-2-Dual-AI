# Testing & Pre-Push Verification Rules

## Mandatory Pre-Push Test Run

All unit tests **must** be updated and executed—with 100% passing results—before any push to `dev` or `main` (and before opening or merging a pull request).

Run the full unit test suite from the repository root:

```powershell
python -m unittest discover -s tests -v
```

Never push code with failing, skipped, or bypassed tests.

## Unit Test Design & Structure

- **Framework & Isolation:** Tests live in `tests/` (named `tests/test_*.py`) and use Python's standard library `unittest` (`unittest.TestCase` and `unittest.IsolatedAsyncioTestCase`) with lightweight Home Assistant/`aiohttp`/`voluptuous` stubs (see `_install_ha_stubs()` in `tests/test_conversation.py`) so the suite runs fast and offline without external dependencies.
- **Mocking External I/O:** Never make real network calls to OpenRouter, Ollama, or live Home Assistant instances in unit tests. Mock `async_get_clientsession`, `hass.services.async_call`, registry lookups (`er`, `dr`, `ar`), and `llm.async_get_apis` / `llm.async_get_api`.
- **Add Tests for Every Change:** Every new feature, behavior change, or bug fix must include unit tests covering both the happy path and failure/edge cases.

## Required Test Coverage Areas (HA Silver+ Standards)

Ensure unit tests cover all core integration surfaces:

1. **Integration Lifecycle (`__init__.py`):**
   - `async_setup_entry` registers the update listener and forwards platform setup (`Platform.CONVERSATION`).
   - `async_unload_entry` cleanly unloads platforms.
   - `update_listener` reloads the config entry when options change.
2. **Config & Options Flows (`config_flow.py`):**
   - Step transitions (`user` -> `models`, `init` -> `models`) and entry creation.
   - Input validation errors (`missing_api_key` for OpenRouter, `invalid_url` for Ollama) and valid submission paths.
   - Dynamic discovery of registered Home Assistant LLM/MCP APIs and pruning of removed API IDs in options flow.
   - Reauthentication flow (if implemented/modified).
3. **Choice Building & Security Guards (`conversation.py`):**
   - `exposed_only` enforcement (excluding unexposed entities when enabled).
   - Excluding `unavailable` / `unknown` entities.
   - `control_granularity` modes (`full`, `compact`, `state_aware`) across supported domains (`light`, `switch`, `climate`, `fan`, `cover`, `media_player`, `script`, `scene`, `weather`).
   - Prioritization scoring (`exposed`, query keyword match, room match) and 255-choice Decisions API cap.
   - Rejecting hallucinated or unoffered entity IDs/actions from System 1 before any service call or System 2 invocation.
4. **Execution Flows & Provider Routing (`conversation.py`):**
   - System 1 -> Service Call -> System 2 flow, including light attribute extraction (`brightness_pct`, `color_temp_kelvin`, `rgb_color`), parameterized scripts, and weather forecast retrieval.
   - `CHAT` turns with and without reactive `llm_api` / MCP tool-calling loops for both OpenRouter and Ollama (`/api/chat`).
   - Error handling and unavailable-entity handling for System 1 failures, System 2 failures, and Home Assistant service call exceptions.

## Pre-Push CI Parity Checks

Because pushing to `dev` triggers GitHub Actions (`.github/workflows/HACS-Test.yml` and `.github/workflows/hassfest.yml`), also verify locally before pushing:
- All JSON files (`manifest.json`, `strings.json`, `translations/en.json`, `hacs.json`) parse cleanly as valid JSON.
- `strings.json` and `translations/en.json` match and reflect any schema keys changed in `config_flow.py`.
