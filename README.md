# System 1 & 2 Dual AI for Home Assistant 

A dual-model conversation agent for Home Assistant's Assist voice and chat pipelines.

By splitting each turn into a **System 1 Decision Engine** (fast, deterministic intent-to-entity routing) and a **System 2 Conversational Engine** (natural spoken/text reply generation), this integration avoids the high latency, token bloat, and tool-calling hallucinations of single-LLM smart home assistants.

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=pwtoothless&category=Intigration&repository=System1-2-Dual-AI)

---

## How It Works

```text
User Command ("Turn on Desk LED's in Peytons Room")
   │
   ▼
[1. Context & Choice Builder]
   • Resolves originating speaker's Area ({room})
   • Collects available entities (excluding unavailable/unknown)
   • Filters to Assist-exposed entities only (default)
   • Builds action choices according to Device Control Granularity
   • Prioritizes by exposure, room, and query keywords (capped at 255 for Decisions API)
   │
   ▼
[2. System 1 — Fast Router]
   • Selects either "CHAT" or a single exact action (e.g., "TURN_ON light.desk_leds (Desk LEDs - Peytons Room)")
   │
   ├──► If "CHAT" ──────────────────────────────────────────────┐
   │                                                            ▼
   └──► If Device Action ──► [3. Home Assistant Service Call] ──► [4. System 2 — Responder]
                              • Verifies entity is available     • Summarizes Action State or answers
                              • Calls domain.service               general questions using {time}
                              • Passes music_query to scripts    • Returns final Assist response
```

---

## Features

- **Configurable Structured Output for System 1:** Optional JSON Schema `enum` constraint (**Prefer Structured Output for System 1**, enabled by default) for LM Studio, OpenAI-compatible endpoints, OpenRouter chat models, and native Ollama `/api/generate`—guaranteeing exact choice output with automatic fallback to plain-text routing if the server rejects it.
- **Hybrid Provider Routing:** Mix and match **Ollama** (local), **LM Studio** (local OpenAI-compatible `/v1/chat/completions`), and **OpenRouter** (cloud) independently for System 1 and System 2.
- **Native OpenRouter Decisions API Support:** Automatically routes decision models (`perplexity/pplx-decider*`, `liquid/d1.1`, `typesafe/*`, or any model containing `decider`/`decision`) to OpenRouter's `/api/alpha/decisions` endpoint using the structured `state` + `questions` schema.
- **Security-First Default (`Assist-Exposed Entities Only`):** Enabled by default so System 1 can only see and control entities you explicitly expose under **Settings → Voice Assistants → Expose**.
- **Configurable Device Control Granularity:** Choose between **Full**, **Compact**, and **Minimal (State-Aware)** action sets to stay comfortably within OpenRouter's **255-option** per-decision limit.
- **Availability Guard & Smart Matching:** Automatically excludes `unavailable` / `unknown` entities from choices, verifies availability before calling services, normalizes curly apostrophes/quotes (e.g., `Desk LED’s` → `Desk LED's`), and includes each entity's Area name in its choice label.
- **Script Parameter Forwarding (Auto-Discovered Fields):** Automatically inspects Home Assistant script `fields` and includes pre-filled JSON parameter templates in System 1's choices. When System 1 selects a parameterized script, System 2 fills in the parameters from your original prompt (using `{room}` and `{device}` context) and executes the script with those variables.
- **Weather & Forecast Support:** Includes Assist-exposed `weather.*` entities as `GET_WEATHER` choices in System 1, automatically fetching current conditions plus `daily` and `hourly` forecasts (`weather.get_forecasts`) for System 2 to answer today/tomorrow weather questions.
- **Originating Device & Room Context:** Resolves both the speaking satellite device (`{device}`) and its area (`{room}`) from `device_id` and passes them to both System 1 and System 2—automatically omitting placeholder `Unknown Area` / `Unknown Device` labels (e.g., when chatting from the web UI or an unassigned device) so System 1 does not mistakenly fall back to `CHAT`.
- **Light Brightness, Color & White Temperature:** Extracts percentage brightness (`brightness_pct`), warm/cool white presets (`color_temp_kelvin`), and named RGB colors (`rgb_color`) directly from your command when turning on lights—without adding extra choices to the 255-option decision budget.
- **Live Options Flow & Custom Hub Naming:** Name each hub during setup or when editing options so multiple instances are easy to tell apart in **Devices & Services** and **Voice Assistants**, and update providers, models, prompts, security scope, granularity, AI/MCP tools, and credentials from the UI at any time without removing the integration.
- **Media Player Controls, Now-Playing & Music Assistant:** Supports `GET_MEDIA_INFO` (asking what song/artist is playing), explicit transport actions (`MEDIA_PLAY`, `MEDIA_PAUSE`, `MEDIA_NEXT`, `MEDIA_PREVIOUS`) in **Full** mode, compact `MEDIA_CONTROL` (resolved by System 2 JSON) in **Compact**/**Minimal** modes, and optional **Music Assistant** integration (`MEDIA_QUEUE` / `MEDIA_TRANSFER` for adding/removing queue items and transferring music between exposed speakers).
- **Indoor Temperature & Humidity Sensors:** Automatically includes Assist-exposed `sensor.*` entities with `device_class` `temperature` or `humidity` as `GET_SENSOR` choices—without flooding the 255-option cap with unrelated sensors.
- **Thermostat & Climate Controls (`SET_CLIMATE` / `GET_CLIMATE`):** Supports setting target temperatures (clamped to `min_temp`–`max_temp`), HVAC modes (`heat`, `cool`, `heat_cool`, `auto`, `dry`, `fan_only`, `off`), preset modes, and fan modes, plus querying current thermostat state.
- **Multi-Action Requests (Multi-Turn System 1):** Supports executing multiple actions in a single request via configurable **Multi-Action Routing Mode**: `Single Action (1 turn)`, `Multi-Action (Up to Max Turns)`, or `Multi-Action (Loop until DONE)`, then summarizing all results in one System 2 response.
- **Reactive AI Tools & MCP Client Support:** Dynamically discovers any registered Home Assistant LLM or Model Context Protocol (MCP) integrations in the UI (`Control Home Assistant / AI Tools (MCP)`) and lets System 2 invoke them during `CHAT` turns—without bloating System 1's 255-option routing budget.

---

## Light Controls (Brightness, Color, Warm & Cool White)

System 1 only needs to select `TURN_ON <light.entity>`—it does **not** need separate options in the 255-choice list for every brightness level or color. When `light.turn_on` is executed, the integration parses supported light attributes from your command and checks the target light's `supported_color_modes` before applying them:

- **Brightness:** Any explicit percentage (`"50%"`, `"75 percent"`, `"0%"`–`"100%"`) → `brightness_pct`
- **Warm & Cool White (`color_temp_kelvin`):**
  - `"warm white"` → `2700 K`
  - `"soft white"` → `3000 K`
  - `"neutral white"` → `4000 K`
  - `"daylight"` → `4500 K`
  - `"cool white"` → `5500 K`
- **Named Colors (`rgb_color`):** `"red"`, `"green"`, `"blue"`, `"yellow"`, `"orange"`, `"purple"`, `"pink"`, `"cyan"`, `"teal"`, `"magenta"`, `"white"`

> **Note:** Arbitrary hex codes, relative adjustments (`"a little brighter"`), and multi-light commands in a single turn are not currently parsed; use explicit percentages, preset white temperatures, or named colors.

---

## Supported Entity Domains

| Domain | Full Mode Actions | Compact Mode Actions | Minimal (State-Aware) Actions |
| :--- | :--- | :--- | :--- |
| `light`, `switch`, `fan` | `TURN_ON`, `TURN_OFF`, `TOGGLE` | `TURN_ON`, `TURN_OFF` | `TURN_OFF` (if `on`) or `TURN_ON` (if `off`) |
| `climate` | `SET_CLIMATE`, `GET_CLIMATE`, `TURN_ON`, `TURN_OFF` | `SET_CLIMATE`, `GET_CLIMATE`, `TURN_OFF` | `SET_CLIMATE`, `GET_CLIMATE` |
| `media_player` | `GET_MEDIA_INFO`, `TURN_ON`, `TURN_OFF`, `MEDIA_PLAY`, `MEDIA_PAUSE`, `MEDIA_NEXT`, `MEDIA_PREVIOUS` (+ `MEDIA_QUEUE`, `MEDIA_TRANSFER` if Music Assistant enabled) | `GET_MEDIA_INFO`, `TURN_ON`, `TURN_OFF`, `MEDIA_CONTROL` | `GET_MEDIA_INFO`, `TURN_OFF`/`TURN_ON`, `MEDIA_CONTROL` |
| `cover` | `OPEN`, `CLOSE` | `OPEN`, `CLOSE` | `CLOSE` (if `open`) or `OPEN` (if `closed`) |
| `script`, `scene` | `EXECUTE` (with pre-filled JSON template for parameterized scripts) | `EXECUTE` | `EXECUTE` |
| `weather` | `GET_WEATHER` | `GET_WEATHER` | `GET_WEATHER` |
| `sensor` (`temperature` / `humidity` only) | `GET_SENSOR` | `GET_SENSOR` | `GET_SENSOR` |

---

## Installation

### Option 1: HACS (Recommended)
1. Open Home Assistant and go to **HACS → Integrations**.
2. Click the three-dot menu (**⋮**) in the top-right corner and select **Custom repositories**.
3. Add this repository's URL and select **Integration** as the category.
4. Search for **System 1 & 2 Dual AI**, click **Download**, and restart Home Assistant.

### Option 2: Manual Installation
1. Copy `custom_components/system_1_2_dual_ai` into your Home Assistant `/config/custom_components/` directory.
2. Restart Home Assistant.

---

## Configuration

1. Go to **Settings → Devices & Services → + Add Integration** and search for **System 1 & 2 Dual AI**.
2. **Step 1 — Name Hub & Select AI Providers:**
   - Optionally enter a **Hub Name** (defaults to `System 1 & 2 Dual AI`). This sets both the integration entry title in **Settings → Devices & Services** and the conversation agent name in **Settings → Voice Assistants**, making it easy to identify and edit the right hub when running multiple instances.
   - Choose `Ollama`, `LM Studio`, or `OpenRouter` for **System 1 Provider (Router)**.
   - Choose `Ollama`, `LM Studio`, or `OpenRouter` for **System 2 Provider (Responder)**.
3. **Step 2 — Configure Models & Credentials:**
   - **System 1 Model:** e.g. `perplexity/pplx-decider-flash-v1.3:free` (OpenRouter) or `tev1-4b-decision` (Ollama).
   - **System 1 Prompt:** Supports `{room}` and `{device}` (resolved from the triggering Assist device and its Area). The default prompt instructs the router to prefer devices in `{room}` when no room is specified, match natural phrasing/synonyms, and select `CHAT` only for non-device requests.
   - **Prefer Structured Output for System 1:** Checked (`true`) by default. Sends a strict JSON Schema `enum` containing the exact allowed choices (using OpenAI `response_format` for LM Studio / OpenRouter chat models / OpenAI-compatible Ollama, or `format` for native Ollama `/api/generate`). If a server or model rejects structured output (HTTP `400`/`422`), the integration automatically logs a warning and falls back to the plain-text choice prompt. OpenRouter's native `/api/alpha/decisions` endpoint is already natively structured and unaffected. See [Structured Output for System 1 (Pros & Cons)](#structured-output-for-system-1-pros--cons) below.
   - **System 2 Model:** e.g. `anthropic/claude-3.5-sonnet`, `google/gemini-2.0-flash-001`, or a local Ollama model.
   - **System 2 Prompt:** Supports `{time}`, `{room}`, and `{device}`. The default prompt instructs the assistant to summarize only verified `Action State` / data payloads and never claim a device changed on a `CHAT` turn without a confirmed tool result. On `CHAT` turns where System 1 executed no device action, the integration also automatically appends a runtime no-action safety guard (even when using a custom System 2 prompt) so smaller models do not hallucinate completed device actions.
   - **Assist-Exposed Entities Only:** Checked (`true`) by default for security.
   - **Device Control Granularity:** Choose `Full`, `Compact`, or `Minimal (State-aware single action)`.
   - **Multi-Action Routing Mode:** Choose `Single Action (1 System 1 turn)`, `Multi-Action (Up to Max Turns)`, or `Multi-Action (Loop until DONE)` (with a 10-turn safety cap).
   - **Max Actions Per Request:** Maximum System 1 turns (`1`–`10`, default `3`) when using `Up to Max Turns` mode.
   - **Using Music Assistant:** Enable to unlock `MEDIA_QUEUE` / `MEDIA_TRANSFER` (and queue/transfer actions in `MEDIA_CONTROL`).
   - **Music Assistant Players (optional):** Leave empty to auto-discover Music Assistant players, or manually select specific `media_player` entities.
   - **Control Home Assistant / AI Tools (MCP) — Used by System 2 only (not System 1):** Optional multi-select populated dynamically from your installed Home Assistant LLM / MCP integrations (none selected by default). Selected MCP servers and tools are provided **only** to **System 2** during `CHAT` turns—**System 1** never calls MCP tools.
   - **OpenRouter API Key** (shown if either provider is OpenRouter) / **Ollama Generate URL** (shown if either provider is Ollama) / **LM Studio URL** (shown if either provider is LM Studio; base URLs like `http://host:1234` or `http://host:1234/v1` are automatically normalized to `/v1/chat/completions`).
4. **Assign to a Voice Assistant:**
   - Go to **Settings → Voice Assistants**, create or edit an assistant, and set **Conversation agent** to **System 1 & 2 Dual AI**.

You can update any of these settings later by clicking **Configure** on the integration card.

---

## Device Control Granularity (255-Option Limit)

OpenRouter's `/api/alpha/decisions` endpoint enforces a hard limit of **255 options per decision**. Because 1 option is always reserved for `CHAT` (general questions), **254 slots** remain for device actions.

If your smart home exceeds 255 total options, the integration automatically scores and prioritizes choices in this order before applying the 255-option cap:
1. **Assist-exposed entities** (`+100` priority)
2. **Query keyword matches** (`+30` per matching word from your command)
3. **Current room / area matches** (`+20` if the entity is in `{room}`)

To keep all of your devices within the 255-option budget without relying on truncation, choose the **Device Control Granularity** that matches your exposed device count:

| Exposed Devices | Recommended Level | Actions / Device | Max Devices Under 255 |
| :--- | :--- | :--- | :--- |
| **1 – 80** | **Full (`On / Off / Toggle`)** | 3 (`2` for covers, `1` for scripts/scenes) | ~84 |
| **81 – 125** | **Compact (`On / Off`)** | 2 (`1` for scripts/scenes) | ~127 |
| **126 – 254** | **Minimal (State-aware single action)** | 1 | 254 |
| **255+** | **Minimal + Assist-Exposed Only** | 1 | 254 active per turn |

### Pros and Cons of Each Level

#### 1. Full (`On / Off / Toggle`) — Default
Generates `TURN_ON`, `TURN_OFF`, and `TOGGLE` for each controllable entity.
- **Pros:**
  - Supports every standard voice phrasing, including explicit `"toggle the kitchen light"` commands.
  - Works reliably even if a device's reported state in Home Assistant is momentarily stale.
- **Cons:**
  - Uses 3 option slots per device, capping out around **84 devices** under the 255-option limit.
  - Higher prompt/choice token count per request.

#### 2. Compact (`On / Off`)
Generates only `TURN_ON` and `TURN_OFF` (omitting `TOGGLE`).
- **Pros:**
  - Increases capacity by **50%** (up to **~127 devices**) while preserving explicit on/off control.
  - Reduces ambiguity for System 1 when choosing between `TURN_ON` and `TOGGLE`.
  - Lower token usage than Full mode.
- **Cons:**
  - Commands that literally ask to `"toggle"` a device will map to `TURN_ON` or `TURN_OFF` instead of `toggle`.

#### 3. Minimal (`State-aware single action`)
Inspects each entity's current state and generates only the opposite action (`TURN_OFF` if currently `on`, `TURN_ON` if currently `off`; `CLOSE` if `open`, `OPEN` if `closed`).
- **Pros:**
  - Maximum capacity: fits up to **254 devices** under the 255-option limit.
  - Lowest token count and fastest routing among all modes.
  - Prevents redundant calls (e.g., turning on a light that is already on).
- **Cons:**
  - If an entity's state in Home Assistant is out of sync with the physical device (e.g., a bulb is physically off but HA still shows `on`), saying `"turn on the light"` will not have a `TURN_ON` choice available.
  - Does not offer `TOGGLE`.

---

## Structured Output for System 1 (Pros & Cons)

When **Prefer Structured Output for System 1** is enabled (default), the integration constrains System 1 to return valid JSON matching `{"choice": "<exact allowed choice>"}` using a strict JSON Schema `enum` of the current turn's `AVAILABLE CHOICES`. If the endpoint returns HTTP `400` or `422` rejecting the schema, it automatically logs a warning and retries once using the plain-text method (`stop: ["\n", "</think>"]`).

### Pros
- **Eliminates rambling and malformed output:** Models can only emit an exact choice string from the list—preventing single-line chatter or mid-sentence self-corrections that would otherwise be mis-parsed (e.g., `TOGGLE ... Wait, use TURN_OFF`).
- **Higher routing reliability on smaller/decision models:** Grammar-constrained decoding forces the model to choose directly from valid options instead of drifting into prose or returning invalid entity IDs.
- **Safer multi-turn and parameterized script choices:** Exact JSON values avoid truncation bugs on long script parameter templates or entity labels.
- **Automatic graceful fallback:** Servers/models that do not support JSON Schema `enum` automatically fall back to the plain-text prompt without breaking Assist.

### Cons
- **Extra latency or grammar compilation overhead:** On local backends (especially MLX / llama.cpp / Ollama), compiling a strict `enum` grammar for 100–255 choices can add slight prompt/decode overhead on the first token compared to unconstrained text.
- **Not supported by every provider or model:** Older OpenAI-compatible servers, some OpenRouter upstream routes, or certain fine-tunes reject `response_format: json_schema` (causing a wasted retry HTTP `400`/`422` until you uncheck the option).
- **Can force a valid-looking wrong choice instead of `CHAT`:** If a model is uncertain, constrained decoding guarantees syntactic validity—not semantic accuracy—so a weak model may still pick a nearby action (such as `TOGGLE` instead of `TURN_ON`) rather than asking for clarification.
- **OpenRouter Decisions API does not need it:** Models routed to `/api/alpha/decisions` already enforce `criteria` natively, so this toggle only applies to chat-completions and native Ollama endpoints.

---

## Security: Assist-Exposed Entities Only

By default, **Assist-Exposed Entities Only** is **enabled (`true`)**.
- **Why:** Prevents System 1 from seeing or acting on sensitive or unexposed entities (such as garage doors, locks, switches for servers/routers, or internal helper scripts) unless you explicitly expose them in **Settings → Voice Assistants → Expose**.
- **When to disable:** Only uncheck this if you intentionally want the LLM to have access to every available entity in the supported domains across your entire Home Assistant instance.

---

## Troubleshooting

- **"An error has occurred, please check Home Assistant Logs."**
  - Returned whenever System 1 fails before any action runs, System 2 fails on a `CHAT` turn (when no action executed), or System 2's tool-calling loop exhausts its retry limit (`5` iterations) or returns an empty reply after a tool error—replacing the previous silent `"Done."` fallback.
  - Check **Settings → System → Logs** for `custom_components.system_1_2_dual_ai.conversation` for the full provider, model, command, and tool history details.
  - Common causes:
    - **Ollama / LM Studio unreachable or HTTP error:** Verify the server URL is reachable from Home Assistant and the model name is loaded.
    - **OpenRouter HTTP 404 / 429:** Switch to an active model (404) or avoid rate-limited `:free` models (429).
    - **Tool loop exhausted:** A small System 2 model kept retrying invalid tool arguments (e.g., passing `name: "light"` instead of `domain: ["light"]` to `HassTurnOn`). Switch to a stronger tool-calling model or disable **AI Tools (MCP)** if you only want System 2 to answer questions and summarize System 1 actions.
- **"Action completed, but the reply generator failed."**
  - System 1 executed a device action, but System 2 threw an error while summarizing the result. Check **Settings → System → Logs** for the System 2 HTTP/timeout error.
- **Assistant says a device was turned on, but nothing happened:**
  - Ensure the target entity is not `unavailable` in Home Assistant and is exposed to Assist (when **Assist-Exposed Entities Only** is enabled).
  - Check **Settings → System → Logs** for `custom_components.system_1_2_dual_ai.conversation` to see whether System 1 routed the command to `CHAT`, returned empty content (common when a reasoning model puts text in `reasoning_content` or hits `max_tokens`), emitted trailing rambling text after a choice, or had a System 2 tool call fail.
- **Debugging edge cases with verbose logs:**
  - Add the following to `configuration.yaml` (or set it via the `logger.set_level` action) to inspect routing decisions, offered choice counts, and System 2 tool calls:
    ```yaml
    logger:
      logs:
        custom_components.system_1_2_dual_ai.conversation: debug
    ```
