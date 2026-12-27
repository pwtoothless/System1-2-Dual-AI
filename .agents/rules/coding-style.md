# Coding Style & Formatting Guidelines

These standards reflect the existing codebase formatting and Home Assistant Python/YAML/JSON conventions used across `System1-2-Dual-AI`.

## Python Structure & Imports

- **Module Header:** Start every Python file with a one-line module docstring (`"""..."""`), followed by a blank line and `from __future__ import annotations`.
- **Import Order:** Group imports into three blocks separated by a single blank line, sorted alphabetically within each block:
  1. Standard library (`datetime`, `json`, `logging`, `re`, `typing`, etc.)
  2. Third-party packages (`aiohttp`, `voluptuous as vol`, `probatio`, etc.)
  3. Home Assistant (`homeassistant.*`) imports
- **Multi-Item Imports:** Use parenthesized imports with trailing commas for multi-name imports (e.g., `from homeassistant.helpers import (...)`).
- **Optional / Fallback Imports:** Wrap version-dependent or test-stubbed imports in `try ... except ImportError:  # pragma: no cover - <reason>`.

## Formatting & Whitespace

- **Indentation:** 4 spaces per level; never use tabs.
- **Quotes:** Use double quotes (`"..."`) for strings and docstrings. Only use single quotes inside double-quoted strings when avoiding backslash escapes (or vice versa in raw/JSON test literals).
- **Trailing Commas:** Include trailing commas on multi-line dicts, lists, tuples, function parameters, and call arguments.
- **Blank Lines:** Two blank lines between top-level functions and classes; one blank line between methods inside a class. End every file with a single trailing newline.
- **Line Wrapping:** Keep lines concise (~88–100 characters max). Wrap long strings using parenthesized implicit concatenation and wrap long calls/schemas with 4-space hanging indents.

## Naming Conventions

- **Files & Packages:** `snake_case` (`system_1_2_dual_ai`, `config_flow.py`, `conversation.py`, `test_conversation.py`).
- **Constants & Logger:** `UPPER_SNAKE_CASE` for module constants (`DOMAIN`, `PLATFORMS`, `VALID_DOMAINS`, `ACTION_SERVICE_MAP`, `DEFAULT_*`, `MAX_*`); use `_LOGGER = logging.getLogger(__name__)`.
- **Classes:** `PascalCase` (`System12DualAIConfigFlow`, `System12DualAIOptionsFlow`, `DualModelConversationEntity`).
- **Functions, Methods & Variables:** `snake_case`.
  - Prefix internal helpers/methods with a leading underscore (`_normalize_text`, `_call_llm`, `_build_choices_array`).
  - Prefix Home Assistant async lifecycle and platform methods with `async_` (`async_setup_entry`, `async_unload_entry`, `async_step_user`, `async_process`).
- **Entity Attributes:** Use Home Assistant `_attr_*` attributes (`_attr_has_entity_name = True`, `_attr_name`, `_attr_supported_features`, `_attr_unique_id`).

## Typing, Docstrings & Comments

- **Type Annotations:** Annotate all function/method parameters and return types using PEP 484 / PEP 604 syntax (`str | None`, `dict[str, Any]`, `list[str]`, `tuple[str, str]`, `-> None`, `-> bool`). Annotate non-trivial module constants (`dict[str, int]`, `list[Platform]`).
- **Docstrings:** Write a concise imperative one-line docstring (`"""..."""`) on every module, class, function, and method.
- **Comments:** Keep inline `#` comments focused on *why* (non-obvious invariants, API limits, fallback behavior), not *what*.

## Async, Logging & Error Handling

- **Async I/O:** Perform all network and Home Assistant I/O asynchronously (`async`/`await`). Reuse Home Assistant's `async_get_clientsession(self.hass)` with explicit `aiohttp.ClientTimeout(...)`; never use blocking HTTP calls or `time.sleep`.
- **Logging:** Use `_LOGGER` with `%s` lazy formatting (e.g., `_LOGGER.warning("...", arg)`) rather than f-strings inside log calls. Never log secrets such as API keys.
- **Graceful Degradation:** Validate external/LLM outputs defensively (e.g., verifying offered choices before calling services) and surface clear, safe error states or spoken fallback messages.

## JSON & YAML Files

- **JSON (`manifest.json`, `strings.json`, `translations/en.json`, `hacs.json`):** Use 2-space indentation, UTF-8 encoding, and no trailing commas. Keep `strings.json` and `translations/en.json` strictly synchronized.
- **YAML (`.github/workflows/*.yml`, `quality_scale.yaml`):** Use 2-space indentation and standard lowercase keys.
