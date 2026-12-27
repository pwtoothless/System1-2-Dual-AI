"""Conversation entity for System 1 & 2 Dual AI."""

from __future__ import annotations

import datetime
import json
import logging
import re
from typing import Any
from urllib.parse import urlparse

import aiohttp

from homeassistant.components import conversation
from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    intent,
    llm,
    service as service_helper,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util.ulid import ulid_now

try:
    from homeassistant.const import CONF_LLM_HASS_API
except ImportError:  # pragma: no cover - fallback for older HA or stubs
    CONF_LLM_HASS_API = "llm_hass_api"

try:
    import probatio
except ImportError:  # pragma: no cover - fallback for lightweight unit test stubs
    probatio = None

_LOGGER = logging.getLogger(__name__)

VALID_DOMAINS = {
    "light",
    "switch",
    "climate",
    "fan",
    "cover",
    "media_player",
    "script",
    "scene",
    "weather",
    "sensor",
}

SENSOR_DEVICE_CLASSES = {"temperature", "humidity"}

ACTION_SERVICE_MAP = {
    "TURN_ON": "turn_on",
    "TURN_OFF": "turn_off",
    "TOGGLE": "toggle",
    "OPEN": "open_cover",
    "CLOSE": "close_cover",
    "EXECUTE": "turn_on",
    "MEDIA_PLAY": "media_play",
    "MEDIA_PAUSE": "media_pause",
    "MEDIA_NEXT": "media_next_track",
    "MEDIA_PREVIOUS": "media_previous_track",
}

MAX_DECISION_CHOICES = 255
CONF_LM_STUDIO_URL = "lm_studio_url"
CONF_SYS1_STRUCTURED_OUTPUT = "sys1_structured_output"
DEFAULT_NAME = "System 1 & 2 Dual AI"
DEFAULT_SYS1_STRUCTURED_OUTPUT = True
MAX_TOOL_ITERATIONS = 5
DEFAULT_MULTI_ACTION_MODE = "max_turns"
DEFAULT_MAX_ACTION_TURNS = 3
MAX_UNTIL_DONE_SAFETY_TURNS = 10
ERROR_SPEECH = "An error has occurred, please check Home Assistant Logs."

NO_ACTION_CHAT_TOOLS_GUARD = (
    "IMPORTANT: No smart home device action was executed by the router on this turn. "
    "Only claim a device was changed if a tool call in this turn explicitly succeeds. "
    "If the user asked to control a device and tool execution fails, report that failure "
    "clearly instead of assuming success."
)
NO_ACTION_NO_TOOLS_GUARD = (
    "IMPORTANT: No smart home device action was executed and no device-control tools are "
    "available on this turn. Never claim a device was turned on, off, or modified. "
    "If the user asked to control a device, politely explain that you could not match or "
    "perform that action; otherwise answer their question concisely."
)

CLIMATE_HVAC_SYNONYMS: dict[str, str] = {
    "heat/cool": "heat_cool",
    "heat and cool": "heat_cool",
    "air conditioning": "cool",
    "heating": "heat",
    "cooling": "cool",
    "fan only": "fan_only",
    "heat": "heat",
    "cool": "cool",
    "auto": "auto",
    "dry": "dry",
    "off": "off",
    "ac": "cool",
}

COLOR_TEMP_PRESETS_KELVIN: dict[str, int] = {
    "warm white": 2700,
    "soft white": 3000,
    "neutral white": 4000,
    "daylight": 4500,
    "cool white": 5500,
}

RGB_COLOR_PRESETS: dict[str, tuple[int, int, int]] = {
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 255, 0),
    "orange": (255, 165, 0),
    "purple": (128, 0, 128),
    "pink": (255, 105, 180),
    "cyan": (0, 255, 255),
    "teal": (0, 128, 128),
    "magenta": (255, 0, 255),
    "white": (255, 255, 255),
}


def _normalize_lm_studio_url(url: str) -> str:
    """Normalize an LM Studio base or endpoint URL to /v1/chat/completions."""
    stripped = url.strip().rstrip("/")
    path = urlparse(stripped).path.rstrip("/")
    if path.endswith("/chat/completions"):
        return stripped
    if path.endswith("/v1"):
        return f"{stripped}/chat/completions"
    return f"{stripped}/v1/chat/completions"


def _normalize_text(text: str) -> str:
    """Normalize curly quotes/apostrophes and whitespace for matching."""
    return (
        text.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .strip()
    )


def _strip_thinking(text: str) -> str:
    """Remove <think>...</think> reasoning blocks from spoken replies."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def _format_location_lines(room_context: str, device_context: str) -> str:
    """Build Room/Device prompt lines, omitting placeholder unknown values."""
    lines: list[str] = []
    if room_context and room_context != "Unknown Area":
        lines.append(f'Room: "{room_context}"')
    if device_context and device_context != "Unknown Device":
        lines.append(f'Device: "{device_context}"')
    return ("\n".join(lines) + "\n") if lines else ""


def _format_system_prompt(
    template: str,
    room_context: str,
    device_context: str,
    current_time: str | None = None,
) -> str:
    """Format a system prompt without injecting 'Unknown Area'/'Unknown Device' literals."""
    room_known = bool(room_context and room_context != "Unknown Area")
    device_known = bool(device_context and device_context != "Unknown Device")

    rendered = template.replace("{entities}", "")
    if current_time is not None:
        rendered = rendered.replace("{time}", current_time)

    # Clean up the default location sentence so unknown placeholders do not confuse
    # System 1 into thinking there are no matching devices in "Unknown Area".
    location_re = re.compile(
        r"The user is in (?:the )?'\{room\}' speaking via '\{device\}'\.\s*"
    )
    if not room_known and not device_known:
        rendered = location_re.sub("", rendered)
        rendered = rendered.replace(
            "prefer matching devices located in '{room}'",
            "prefer the closest matching device by name across all rooms",
        )
    elif not room_known:
        rendered = location_re.sub(f"The user is speaking via '{device_context}'. ", rendered)
        rendered = rendered.replace(
            "prefer matching devices located in '{room}'",
            "prefer the closest matching device by name across all rooms",
        )
    elif not device_known:
        rendered = location_re.sub(f"The user is in '{room_context}'. ", rendered)

    room_replacement = room_context if room_known else "any room"
    device_replacement = device_context if device_known else "the current device"
    return (
        rendered.replace("{room}", room_replacement)
        .replace("{device}", device_replacement)
        .strip()
    )


def _build_decision_json_schema(choices_list: list[str]) -> dict[str, Any]:
    """Build a strict JSON Schema constraining System 1 to an exact choice enum."""
    return {
        "type": "object",
        "properties": {
            "choice": {
                "type": "string",
                "enum": list(choices_list),
            }
        },
        "required": ["choice"],
        "additionalProperties": False,
    }


def _extract_structured_choice(raw: str) -> str | None:
    """Extract the 'choice' value from a structured JSON decision response, if present."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    if not cleaned.startswith("{"):
        return None
    try:
        parsed = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(parsed, dict) and isinstance(parsed.get("choice"), str):
        return parsed["choice"].strip()
    return None


def _format_llm_tool(
    tool: llm.Tool, custom_serializer: Any = None
) -> dict[str, Any]:
    """Convert a Home Assistant llm.Tool into an OpenAI function tool schema."""
    unsupported_keys = {"oneOf", "anyOf", "allOf"}
    if probatio is not None:
        schema = probatio.to_openapi(
            tool.parameters,
            custom_serializer=custom_serializer,
            openapi_version="3.1.0",
        )
    elif isinstance(tool.parameters, dict):
        schema = dict(tool.parameters)
    else:
        schema = {"type": "object", "properties": {}}
    schema = {k: v for k, v in schema.items() if k not in unsupported_keys}
    function_def: dict[str, Any] = {
        "name": tool.name,
        "parameters": schema,
    }
    if tool.description:
        function_def["description"] = tool.description
    return {"type": "function", "function": function_def}


async def _execute_llm_tool(
    llm_api: llm.APIInstance,
    tool_name: str,
    raw_args: Any,
    tool_call_id: str,
) -> dict[str, Any]:
    """Execute a Home Assistant llm.Tool call safely and return a JSON-serializable dict."""
    if isinstance(raw_args, dict):
        tool_args = raw_args
    elif isinstance(raw_args, str) and raw_args.strip():
        try:
            parsed = json.loads(raw_args)
        except json.JSONDecodeError as err:
            _LOGGER.warning(
                "System 2 tool '%s' received invalid JSON arguments: %s (raw=%r)",
                tool_name,
                err,
                raw_args[:200],
            )
            return {"error": f"Invalid JSON arguments for {tool_name}: {err}"}
        if not isinstance(parsed, dict):
            _LOGGER.warning(
                "System 2 tool '%s' expected JSON object arguments but got %s",
                tool_name,
                type(parsed).__name__,
            )
            return {"error": f"Tool arguments for {tool_name} must be a JSON object."}
        tool_args = parsed
    else:
        tool_args = {}

    arg_keys = sorted(tool_args.keys())
    try:
        result = await llm_api.async_call_tool(
            llm.ToolInput(
                tool_name=tool_name,
                tool_args=tool_args,
                id=tool_call_id,
            )
        )
        if hasattr(result, "data"):
            is_error = bool(getattr(result, "error", False))
            if is_error:
                _LOGGER.warning(
                    "System 2 tool '%s' reported an error (arg_keys=%s): %s",
                    tool_name,
                    arg_keys,
                    str(result.data)[:300],
                )
            elif isinstance(result.data, dict) and result.data.get("error"):
                _LOGGER.warning(
                    "System 2 tool '%s' returned an error payload (arg_keys=%s): %s",
                    tool_name,
                    arg_keys,
                    str(result.data)[:300],
                )
            return {"data": result.data, "error": is_error}
        if isinstance(result, dict) and result.get("error"):
            _LOGGER.warning(
                "System 2 tool '%s' returned an error payload (arg_keys=%s): %s",
                tool_name,
                arg_keys,
                str(result)[:300],
            )
        return {"data": result, "error": False}
    except Exception as err:
        _LOGGER.warning(
            "System 2 tool '%s' raised an exception (arg_keys=%s): %s",
            tool_name,
            arg_keys,
            err,
        )
        return {"error": str(err)}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the System 1 & 2 Dual AI conversation entity."""
    config_data = dict(config_entry.data)
    config_data.update(config_entry.options)
    if not (config_data.get(CONF_NAME) or "").strip() and getattr(
        config_entry, "title", None
    ):
        config_data[CONF_NAME] = config_entry.title
    async_add_entities(
        [DualModelConversationEntity(hass, config_entry.entry_id, config_data)]
    )


class DualModelConversationEntity(conversation.ConversationEntity):
    """Dual-model (System 1 router + System 2 responder) conversation entity."""

    _attr_has_entity_name = True
    _attr_name = DEFAULT_NAME
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(
        self, hass: HomeAssistant, entry_id: str, config_data: dict[str, Any]
    ) -> None:
        """Initialize the conversation entity."""
        self.hass = hass
        self._attr_unique_id = entry_id
        self.config_data = config_data
        raw_name = config_data.get(CONF_NAME)
        self._attr_name = (
            raw_name.strip()
            if isinstance(raw_name, str) and raw_name.strip()
            else DEFAULT_NAME
        )
        self.default_sys1 = (
            "You are a fast, deterministic smart home command router. "
            "The user is in '{room}' speaking via '{device}'. "
            "Choose the single best action from AVAILABLE CHOICES to fulfill the user's request. "
            "If the user refers to a device without naming a room (for example, 'the light' or "
            "'the fan'), prefer matching devices located in '{room}'. "
            "Match natural phrasing and synonyms (such as 'lamp', 'lights', 'turn up', or "
            "'switch off') to the closest available choice. "
            "Select 'CHAT' ONLY for general questions, greetings, external-tool requests, or "
            "requests that cannot be fulfilled by any available device, script, scene, weather, "
            "sensor, climate, or media choice. "
            "Never select 'CHAT' when an available choice can directly fulfill a smart home command."
        )
        self.default_sys2 = (
            "You are a helpful, concise smart home assistant. "
            "The current time is {time}. "
            "The user is in '{room}' speaking via '{device}'. "
            "Follow the provided context strictly and keep replies natural and brief for voice output. "
            "When Action State or Multi-Action Results are provided, summarize what actually "
            "succeeded or failed in a single concise sentence. "
            "When Weather Data, Sensor Data, Media Player Data, or Climate Data is provided, "
            "answer using only those values. "
            "When no Action State is provided (a CHAT turn), answer concisely or use any "
            "available tools—never invent or claim that a smart home device was changed unless "
            "a tool call or Action State confirms it succeeded."
        )

    @property
    def supported_languages(self) -> list[str] | str:
        """Return supported languages."""
        return "*"

    async def _call_openai_chat_completions(
        self,
        session: aiohttp.ClientSession,
        url: str,
        model: str,
        sys_prompt: str,
        user_prompt: str,
        choices_list: list[str] | None,
        provider_label: str,
        headers: dict[str, str] | None = None,
        timeout_s: int = 45,
    ) -> str:
        """Call an OpenAI-compatible /v1/chat/completions endpoint."""
        use_structured = bool(
            choices_list
            and self.config_data.get(
                CONF_SYS1_STRUCTURED_OUTPUT, DEFAULT_SYS1_STRUCTURED_OUTPUT
            )
        )

        async def _send(with_structured: bool) -> tuple[int, dict[str, Any] | str]:
            sys_prompt_final = sys_prompt
            if choices_list:
                instruction = (
                    'Reply ONLY with valid JSON matching {"choice": "<exact choice>"}.'
                    if with_structured
                    else "Reply ONLY with the exact text of one of the choices above."
                )
                sys_prompt_final += (
                    "\n\nAVAILABLE CHOICES:\n"
                    + "\n".join(choices_list)
                    + f"\n\n{instruction}"
                )

            payload: dict[str, Any] = {
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_prompt_final},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.0,
                "stream": False,
            }
            if choices_list:
                # Stop right after the chosen line in plain-text mode so small/decision
                # models do not ramble or loop until the HTTP timeout fires.
                payload["max_tokens"] = 128
                if with_structured:
                    payload["response_format"] = {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "system1_decision",
                            "strict": True,
                            "schema": _build_decision_json_schema(choices_list),
                        },
                    }
                else:
                    payload["stop"] = ["\n", "</think>"]

            post_kwargs: dict[str, Any] = {
                "json": payload,
                "timeout": aiohttp.ClientTimeout(total=timeout_s),
            }
            if headers:
                post_kwargs["headers"] = headers

            async with session.post(url, **post_kwargs) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    return resp.status, body[:500]
                return resp.status, await resp.json()

        status, res_or_body = await _send(use_structured)
        if (
            use_structured
            and status in (400, 422)
        ):
            _LOGGER.warning(
                "System 1 (%s model '%s') rejected structured output (HTTP %s: %s); "
                "falling back to plain-text choice prompt. Disable 'Prefer Structured Output' "
                "in options to skip this retry.",
                provider_label,
                model,
                status,
                res_or_body,
            )
            use_structured = False
            status, res_or_body = await _send(False)

        if status >= 400:
            raise RuntimeError(f"{provider_label} HTTP {status}: {res_or_body}")
        res = res_or_body
        if not isinstance(res, dict):
            raise RuntimeError(f"{provider_label} returned an unexpected response")
        if "error" in res:
            raise RuntimeError(str(res["error"]))
        choices = res.get("choices") or []
        if not choices:
            raise RuntimeError(f"{provider_label} returned no choices")
        first_choice = choices[0]
        message = first_choice.get("message") or {}
        finish_reason = first_choice.get("finish_reason")
        reasoning_content = str(message.get("reasoning_content") or "").strip()
        raw = str(message.get("content") or "").strip()
        if not raw:
            if reasoning_content or finish_reason == "length":
                _LOGGER.warning(
                    "%s model '%s' returned empty content (finish_reason=%s, "
                    "reasoning_chars=%s); it may be a reasoning model that spent "
                    "its token budget before outputting an answer.",
                    provider_label,
                    model,
                    finish_reason,
                    len(reasoning_content),
                )
            else:
                _LOGGER.warning(
                    "%s model '%s' returned empty content (finish_reason=%s).",
                    provider_label,
                    model,
                    finish_reason,
                )
        if choices_list:
            structured_choice = _extract_structured_choice(raw)
            if structured_choice is not None:
                return structured_choice
            if use_structured and raw:
                _LOGGER.warning(
                    "System 1 (%s model '%s') did not return valid structured JSON "
                    "choice (%r); falling back to plain-text first-line parsing.",
                    provider_label,
                    model,
                    raw[:200],
                )
            # Use the first non-empty line in case the server ignores stop.
            non_empty_lines = [
                line.strip() for line in raw.splitlines() if line.strip()
            ]
            if len(non_empty_lines) > 1:
                _LOGGER.warning(
                    "System 1 (%s model '%s') returned multi-line output (%s lines); "
                    "using first line %r. Consider enabling Structured Output or "
                    "switching to a non-reasoning router model.",
                    provider_label,
                    model,
                    len(non_empty_lines),
                    non_empty_lines[0][:160],
                )
            return non_empty_lines[0] if non_empty_lines else raw
        return _strip_thinking(raw)

    async def _run_tool_loop(
        self,
        session: aiohttp.ClientSession,
        provider: str,
        endpoint_url: str,
        headers: dict[str, str] | None,
        model: str,
        sys_prompt: str,
        user_prompt: str,
        formatted_tools: list[dict[str, Any]],
        llm_api: llm.APIInstance,
    ) -> str:
        """Run a multi-turn tool-calling chat loop against OpenRouter, Ollama, or LM Studio."""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ]

        def _build_payload(include_tools: bool) -> dict[str, Any]:
            if provider == "Ollama":
                body: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "stream": False,
                    "options": {"temperature": 0.1},
                }
                if include_tools:
                    body["tools"] = formatted_tools
                return body
            body = {
                "model": model,
                "messages": messages,
                "temperature": 0.1,
            }
            if include_tools:
                body["tools"] = formatted_tools
                body["tool_choice"] = "auto"
            return body

        async def _post_chat(include_tools: bool) -> dict[str, Any]:
            async with session.post(
                endpoint_url,
                headers=headers,
                json=_build_payload(include_tools),
                timeout=aiohttp.ClientTimeout(total=45),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    raise RuntimeError(f"{provider} HTTP {resp.status}: {body[:500]}")
                res = await resp.json()
                if "error" in res:
                    raise RuntimeError(str(res["error"]))
                if provider == "Ollama":
                    return res.get("message") or {}
                choices = res.get("choices") or []
                if not choices:
                    raise RuntimeError(f"{provider} returned no choices")
                return choices[0]["message"]

        used_tools = False
        had_tool_error = False
        tool_history: list[dict[str, Any]] = []
        for iteration in range(1, MAX_TOOL_ITERATIONS + 1):
            msg = await _post_chat(include_tools=True)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                raw_content = str(msg.get("content") or "")
                reply = _strip_thinking(raw_content)
                if not reply:
                    reasoning_chars = len(str(msg.get("reasoning_content") or "").strip())
                    if had_tool_error or not used_tools:
                        _LOGGER.error(
                            "System 2 (%s model '%s') returned empty reply content "
                            "after %s iteration(s) (used_tools=%s, had_tool_error=%s, "
                            "reasoning_chars=%s, tool_history=%s).",
                            provider,
                            model,
                            iteration,
                            used_tools,
                            had_tool_error,
                            reasoning_chars,
                            tool_history,
                        )
                        return ERROR_SPEECH
                    _LOGGER.warning(
                        "System 2 (%s model '%s') returned empty reply content after "
                        "%s tool iteration(s) with successful tools (reasoning_chars=%s).",
                        provider,
                        model,
                        iteration,
                        reasoning_chars,
                    )
                    return "Done."
                return reply

            used_tools = True
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": (
                    msg.get("content")
                    if provider != "Ollama"
                    else (msg.get("content") or "")
                ),
                "tool_calls": tool_calls,
            }
            messages.append(assistant_msg)

            for tc in tool_calls:
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "")
                tc_id = str(tc.get("id") or ulid_now())
                _LOGGER.debug(
                    "System 2 (%s model '%s') invoking tool '%s' (iteration %s/%s).",
                    provider,
                    model,
                    fn_name,
                    iteration,
                    MAX_TOOL_ITERATIONS,
                )
                res_payload = await _execute_llm_tool(
                    llm_api,
                    fn_name,
                    fn.get("arguments"),
                    tc_id,
                )
                entry_error = bool(res_payload.get("error")) or (
                    isinstance(res_payload.get("data"), dict)
                    and bool(res_payload["data"].get("error"))
                )
                if entry_error:
                    had_tool_error = True
                tool_history.append(
                    {
                        "tool": fn_name,
                        "iteration": iteration,
                        "error": entry_error,
                        "summary": str(res_payload.get("error") or res_payload.get("data") or "")[:200],
                    }
                )
                tool_msg: dict[str, Any] = {
                    "role": "tool",
                    "content": json.dumps(res_payload, default=str),
                }
                if provider != "Ollama":
                    tool_msg["tool_call_id"] = tc_id
                messages.append(tool_msg)

        _LOGGER.error(
            "System 2 (%s model '%s') exhausted MAX_TOOL_ITERATIONS (%s) without "
            "producing a final reply (had_tool_error=%s, tool_history=%s). "
            "Aborting instead of retrying without tools.",
            provider,
            model,
            MAX_TOOL_ITERATIONS,
            had_tool_error,
            tool_history,
        )
        return ERROR_SPEECH

    async def _call_llm(
        self,
        session: aiohttp.ClientSession,
        provider: str | None,
        model: str | None,
        sys_prompt: str,
        user_prompt: str,
        choices_list: list[str] | None = None,
        llm_api: llm.APIInstance | None = None,
    ) -> str:
        """Call the configured LLM provider and return the text response."""
        if not provider or not model:
            raise ValueError("LLM provider and model must be configured")

        formatted_tools: list[dict[str, Any]] = []
        effective_sys_prompt = sys_prompt
        if llm_api is not None and llm_api.tools and not choices_list:
            if llm_api.api_prompt:
                effective_sys_prompt = f"{sys_prompt}\n\n{llm_api.api_prompt}"
            formatted_tools = [
                _format_llm_tool(tool, llm_api.custom_serializer)
                for tool in llm_api.tools
            ]

        if provider == "Ollama":
            url = self.config_data.get(CONF_URL)
            if not url:
                raise ValueError("Ollama URL is not configured")

            # Support users who pointed the Ollama URL at an OpenAI-compatible
            # /v1/chat/completions endpoint (such as LM Studio or Ollama's /v1).
            if urlparse(url.strip()).path.rstrip("/").endswith("/chat/completions"):
                if formatted_tools and llm_api is not None:
                    return await self._run_tool_loop(
                        session,
                        "LM Studio",
                        url.strip(),
                        None,
                        model,
                        effective_sys_prompt,
                        user_prompt,
                        formatted_tools,
                        llm_api,
                    )
                return await self._call_openai_chat_completions(
                    session,
                    url.strip(),
                    model,
                    effective_sys_prompt,
                    user_prompt,
                    choices_list,
                    provider_label="Ollama",
                )

            if formatted_tools and llm_api is not None:
                stripped_url = url.rstrip("/")
                chat_url = (
                    stripped_url[: -len("/api/generate")] + "/api/chat"
                    if stripped_url.endswith("/api/generate")
                    else url
                )
                return await self._run_tool_loop(
                    session,
                    "Ollama",
                    chat_url,
                    None,
                    model,
                    effective_sys_prompt,
                    user_prompt,
                    formatted_tools,
                    llm_api,
                )

            use_structured = bool(
                choices_list
                and self.config_data.get(
                    CONF_SYS1_STRUCTURED_OUTPUT, DEFAULT_SYS1_STRUCTURED_OUTPUT
                )
            )

            async def _post_ollama(with_structured: bool) -> tuple[int, dict[str, Any] | str]:
                full_prompt = f"{effective_sys_prompt}\n\n{user_prompt}"
                if choices_list:
                    instruction = (
                        'Reply ONLY with valid JSON matching {"choice": "<exact choice>"}.'
                        if with_structured
                        else "Reply ONLY with the exact text of one of the choices above."
                    )
                    full_prompt += (
                        "\n\nAVAILABLE CHOICES:\n"
                        + "\n".join(choices_list)
                        + f"\n\n{instruction}"
                    )

                payload: dict[str, Any] = {
                    "model": model,
                    "prompt": full_prompt,
                    "stream": False,
                    "options": {"temperature": 0.0},
                }
                if with_structured and choices_list:
                    payload["format"] = _build_decision_json_schema(choices_list)

                async with session.post(
                    url, json=payload, timeout=aiohttp.ClientTimeout(total=20)
                ) as resp:
                    if resp.status >= 400:
                        body = await resp.text()
                        return resp.status, body[:200]
                    return resp.status, await resp.json()

            status, res_or_body = await _post_ollama(use_structured)
            if use_structured and status in (400, 422):
                _LOGGER.warning(
                    "System 1 (Ollama model '%s') rejected structured output (HTTP %s: %s); "
                    "falling back to plain-text choice prompt. Disable 'Prefer Structured Output' "
                    "in options to skip this retry.",
                    model,
                    status,
                    res_or_body,
                )
                use_structured = False
                status, res_or_body = await _post_ollama(False)
            if status >= 400:
                raise RuntimeError(f"Ollama HTTP {status}: {res_or_body}")
            res = res_or_body
            if not isinstance(res, dict):
                raise RuntimeError("Ollama returned an unexpected response")
            if "error" in res:
                raise RuntimeError(str(res["error"]))
            raw = str(res.get("response", "")).strip()
            if choices_list:
                structured_choice = _extract_structured_choice(raw)
                if structured_choice is not None:
                    return structured_choice
                if use_structured and raw:
                    _LOGGER.warning(
                        "System 1 (Ollama model '%s') did not return valid structured JSON "
                        "choice (%r); falling back to raw text.",
                        model,
                        raw[:200],
                    )
                return raw
            return _strip_thinking(raw)

        if provider == "LM Studio":
            raw_url = self.config_data.get(CONF_LM_STUDIO_URL) or self.config_data.get(
                CONF_URL
            )
            if not raw_url:
                raise ValueError("LM Studio URL is not configured")

            normalized_url = _normalize_lm_studio_url(raw_url)
            if formatted_tools and llm_api is not None:
                return await self._run_tool_loop(
                    session,
                    "LM Studio",
                    normalized_url,
                    None,
                    model,
                    effective_sys_prompt,
                    user_prompt,
                    formatted_tools,
                    llm_api,
                )
            return await self._call_openai_chat_completions(
                session,
                normalized_url,
                model,
                effective_sys_prompt,
                user_prompt,
                choices_list,
                provider_label="LM Studio",
            )

        if provider == "OpenRouter":
            api_key = self.config_data.get(CONF_API_KEY)
            if not api_key:
                raise ValueError("OpenRouter API key is not configured")

            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }

            is_decisions_model = (
                model in ("liquid/d1.1",)
                or model.startswith("typesafe/")
                or "decider" in model.lower()
                or "decision" in model.lower()
            )
            if is_decisions_model:
                api_url = "https://openrouter.ai/api/alpha/decisions"
                if choices_list:
                    capped = choices_list[:MAX_DECISION_CHOICES]
                    criteria = {choice: choice for choice in capped}
                else:
                    criteria = {"CHAT": "General question or conversation"}
                payload: dict[str, Any] = {
                    "model": model,
                    "state": {"command": user_prompt},
                    "questions": {
                        "action": {
                            "type": "choice",
                            "instructions": effective_sys_prompt,
                            "criteria": criteria,
                        }
                    },
                }
            else:
                api_url = "https://openrouter.ai/api/v1/chat/completions"
                if formatted_tools and llm_api is not None:
                    return await self._run_tool_loop(
                        session,
                        "OpenRouter",
                        api_url,
                        headers,
                        model,
                        effective_sys_prompt,
                        user_prompt,
                        formatted_tools,
                        llm_api,
                    )

                return await self._call_openai_chat_completions(
                    session,
                    api_url,
                    model,
                    effective_sys_prompt,
                    user_prompt,
                    choices_list,
                    provider_label="OpenRouter",
                    headers=headers,
                    timeout_s=15,
                )

            async with session.post(
                api_url,
                headers=headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status >= 400:
                    body = await resp.text()
                    raise RuntimeError(f"OpenRouter HTTP {resp.status}: {body[:500]}")
                res = await resp.json()
                if "error" in res:
                    raise RuntimeError(str(res["error"]))
                if is_decisions_model:
                    decisions = res.get("decisions") or res.get("answers") or {}
                    action_res = decisions.get("action")
                    if isinstance(action_res, dict):
                        if "choice" in action_res:
                            return str(action_res["choice"]).strip()
                        if "value" in action_res:
                            return str(action_res["value"]).strip()
                    if isinstance(action_res, str):
                        return action_res.strip()
                    raise RuntimeError(f"Unexpected decisions response: {res}")
                choices = res.get("choices") or []
                if not choices:
                    raise RuntimeError("OpenRouter returned no choices")
                raw = str(choices[0]["message"]["content"]).strip()
                return raw if choices_list else _strip_thinking(raw)

        raise ValueError(f"Unsupported provider: {provider}")

    def _resolve_device_context(self, device_id: str | None) -> tuple[str, str]:
        """Resolve the originating device name and area name."""
        if not device_id:
            return "Unknown Device", "Unknown Area"
        device = dr.async_get(self.hass).async_get(device_id)
        if not device:
            return "Unknown Device", "Unknown Area"
        raw_name = device.name_by_user or device.name
        device_name = _normalize_text(raw_name) if raw_name else "Unknown Device"
        room_name = "Unknown Area"
        if device.area_id:
            area = ar.async_get(self.hass).async_get_area(device.area_id)
            if area:
                room_name = _normalize_text(area.name)
        return device_name, room_name

    @staticmethod
    def _get_script_fields(
        script_descriptions: dict[str, Any], entity_id: str
    ) -> dict[str, dict[str, Any]]:
        """Return field metadata for a script entity from service descriptions."""
        if "." not in entity_id:
            return {}
        object_id = entity_id.split(".", 1)[1]
        desc = script_descriptions.get(object_id)
        if not isinstance(desc, dict):
            return {}
        fields = desc.get("fields")
        if not isinstance(fields, dict):
            return {}
        return {k: v for k, v in fields.items() if isinstance(v, dict)}

    @staticmethod
    def _build_script_param_template(
        fields: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Build a pre-filled JSON parameter template for a script."""
        template: dict[str, Any] = {}
        for field_name, field_info in fields.items():
            if "default" in field_info and field_info["default"] is not None:
                template[field_name] = field_info["default"]
            else:
                template[field_name] = ""
        return template

    @staticmethod
    def _parse_json_object(text: str) -> dict[str, Any]:
        """Extract and parse a JSON object from an LLM response."""
        cleaned = (text or "").strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned).strip()
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end < start:
            raise ValueError("No JSON object found in LLM response")
        parsed = json.loads(cleaned[start : end + 1])
        if not isinstance(parsed, dict):
            raise ValueError("Parsed JSON is not an object")
        return parsed

    def _get_entity_area_name(
        self,
        entity_id: str,
        ent_reg: er.EntityRegistry,
        dev_reg: dr.DeviceRegistry,
        area_reg: ar.AreaRegistry,
    ) -> str | None:
        """Return the normalized area name for an entity, if assigned."""
        ent_entry = ent_reg.async_get(entity_id)
        if not ent_entry:
            return None
        area_id = ent_entry.area_id
        if not area_id and ent_entry.device_id:
            device = dev_reg.async_get(ent_entry.device_id)
            if device:
                area_id = device.area_id
        if area_id:
            area = area_reg.async_get_area(area_id)
            if area:
                return _normalize_text(area.name)
        return None

    def _is_music_assistant_player(
        self, entity_id: str, state: Any, ent_reg: er.EntityRegistry
    ) -> bool:
        """Return True if Music Assistant is enabled and this entity is an MA player."""
        if not self.config_data.get("use_music_assistant", False):
            return False
        manual_players = self.config_data.get("music_assistant_players") or []
        if isinstance(manual_players, str):
            manual_players = [manual_players]
        if manual_players:
            return entity_id in manual_players

        ent_entry = ent_reg.async_get(entity_id)
        if ent_entry and getattr(ent_entry, "platform", None) == "music_assistant":
            return True
        attrs = getattr(state, "attributes", {}) or {}
        if attrs.get("mass_player_type") is not None:
            return True
        return "music_assistant" in str(attrs.get("attribution", "")).lower()

    def _build_choices_array(
        self,
        room_context: str,
        user_text: str,
        script_descriptions: dict[str, Any] | None = None,
    ) -> list[str]:
        """Build prioritized, available entity action choices for System 1."""
        ent_reg = er.async_get(self.hass)
        dev_reg = dr.async_get(self.hass)
        area_reg = ar.async_get(self.hass)

        query_tokens = {
            tok
            for tok in re.findall(r"[a-z0-9]+", _normalize_text(user_text).lower())
            if len(tok) >= 3
        }
        room_lower = room_context.lower()

        exposed_only = self.config_data.get("exposed_only", True)
        granularity = self.config_data.get("control_granularity", "full")

        scored_choices: list[tuple[int, str]] = []

        for state in self.hass.states.async_all():
            if state.domain not in VALID_DOMAINS:
                continue
            if state.state in ("unavailable", "unknown"):
                continue
            if state.domain == "sensor":
                dev_class = (state.attributes or {}).get("device_class")
                if dev_class not in SENSOR_DEVICE_CLASSES:
                    continue

            eid = state.entity_id
            try:
                exposed = async_should_expose(self.hass, conversation.DOMAIN, eid)
            except Exception:
                exposed = True

            if exposed_only and not exposed:
                continue

            name = _normalize_text(state.name).replace('"', "").replace("'", "")
            area_name = self._get_entity_area_name(eid, ent_reg, dev_reg, area_reg)
            label = f"{name} - {area_name}" if area_name else name

            # Score relevance so the 255-option cap never drops target entities.
            score = 0
            if exposed:
                score += 100
            label_lower = f"{label} {eid}".lower().replace("'", "")
            if area_name and area_name.lower() == room_lower:
                score += 20
            for tok in query_tokens:
                if tok in label_lower:
                    score += 30

            if state.domain == "script":
                fields = self._get_script_fields(script_descriptions or {}, eid)
                if fields:
                    template = self._build_script_param_template(fields)
                    scored_choices.append(
                        (score, f"EXECUTE {eid} ({label}) {json.dumps(template)}")
                    )
                else:
                    scored_choices.append((score, f"EXECUTE {eid} ({label})"))
            elif state.domain == "scene":
                scored_choices.append((score, f"EXECUTE {eid} ({label})"))
            elif state.domain == "weather":
                scored_choices.append((score, f"GET_WEATHER {eid} ({label})"))
            elif state.domain == "sensor":
                scored_choices.append((score, f"GET_SENSOR {eid} ({label})"))
            elif state.domain == "media_player":
                scored_choices.append((score, f"GET_MEDIA_INFO {eid} ({label})"))
                is_ma = self._is_music_assistant_player(eid, state, ent_reg)
                if granularity == "full":
                    for act in (
                        "TURN_ON",
                        "TURN_OFF",
                        "MEDIA_PLAY",
                        "MEDIA_PAUSE",
                        "MEDIA_NEXT",
                        "MEDIA_PREVIOUS",
                    ):
                        scored_choices.append((score, f"{act} {eid} ({label})"))
                    if is_ma:
                        scored_choices.append((score, f"MEDIA_QUEUE {eid} ({label})"))
                        scored_choices.append((score, f"MEDIA_TRANSFER {eid} ({label})"))
                elif granularity == "compact":
                    scored_choices.append((score, f"TURN_ON {eid} ({label})"))
                    scored_choices.append((score, f"TURN_OFF {eid} ({label})"))
                    scored_choices.append((score, f"MEDIA_CONTROL {eid} ({label})"))
                else:
                    action = "TURN_OFF" if state.state == "on" else "TURN_ON"
                    scored_choices.append((score, f"{action} {eid} ({label})"))
                    scored_choices.append((score, f"MEDIA_CONTROL {eid} ({label})"))
            elif state.domain == "climate":
                scored_choices.append((score, f"SET_CLIMATE {eid} ({label})"))
                scored_choices.append((score, f"GET_CLIMATE {eid} ({label})"))
                if granularity == "full":
                    scored_choices.append((score, f"TURN_ON {eid} ({label})"))
                    scored_choices.append((score, f"TURN_OFF {eid} ({label})"))
                elif granularity == "compact":
                    scored_choices.append((score, f"TURN_OFF {eid} ({label})"))
            elif state.domain == "cover":
                if granularity == "state_aware":
                    action = "CLOSE" if state.state == "open" else "OPEN"
                    scored_choices.append((score, f"{action} {eid} ({label})"))
                else:
                    scored_choices.append((score, f"OPEN {eid} ({label})"))
                    scored_choices.append((score, f"CLOSE {eid} ({label})"))
            elif granularity == "state_aware":
                action = "TURN_OFF" if state.state == "on" else "TURN_ON"
                scored_choices.append((score, f"{action} {eid} ({label})"))
            elif granularity == "compact":
                scored_choices.append((score, f"TURN_ON {eid} ({label})"))
                scored_choices.append((score, f"TURN_OFF {eid} ({label})"))
            else:
                scored_choices.append((score, f"TURN_ON {eid} ({label})"))
                scored_choices.append((score, f"TURN_OFF {eid} ({label})"))
                scored_choices.append((score, f"TOGGLE {eid} ({label})"))

        scored_choices.sort(key=lambda item: item[0], reverse=True)
        return ["CHAT"] + [choice for _, choice in scored_choices]

    @staticmethod
    def _extract_allowed_entries(choices_array: list[str]) -> set[tuple[str, str]]:
        """Extract the set of offered (action, entity_id) pairs from choices_array."""
        allowed: set[tuple[str, str]] = set()
        for choice in choices_array:
            cleaned = (choice or "").strip()
            if not cleaned or cleaned.upper() in ("CHAT", "DONE"):
                continue
            parts = cleaned.split(" ", 2)
            if len(parts) >= 2:
                allowed.add((parts[0].upper(), parts[1]))
        return allowed

    def _parse_decision(
        self,
        decision: str,
        raw_text: str,
        allowed_entries: set[tuple[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Parse System 1's selected choice into a service call dict."""
        cleaned = (decision or "").strip()
        if not cleaned:
            _LOGGER.warning(
                "System 1 returned an empty decision for command %r; defaulting to CHAT. "
                "Check whether your System 1 model is emitting reasoning text or hitting "
                "max_tokens before producing a choice.",
                raw_text,
            )
            return {"domain": "chat", "service": "chat", "entity_id": "none"}
        if cleaned.upper() == "CHAT":
            return {"domain": "chat", "service": "chat", "entity_id": "none"}
        if cleaned.upper() == "DONE":
            return {"domain": "done", "service": "done", "entity_id": "none"}

        parts = cleaned.split(" ")
        action = parts[0].upper()
        entity_id = parts[1] if len(parts) > 1 else "none"

        if allowed_entries is not None and (action, entity_id) not in allowed_entries:
            _LOGGER.warning(
                "Rejected System 1 decision not in offered choices: action=%s "
                "entity_id=%s raw_decision=%r command=%r (offered_choices=%s). "
                "Consider enabling Structured Output or checking Assist exposure.",
                action,
                entity_id,
                cleaned[:200],
                raw_text,
                len(allowed_entries),
            )
            return {
                "domain": "not_found",
                "service": "not_found",
                "entity_id": entity_id,
                "rejected": True,
            }

        domain = entity_id.split(".")[0] if "." in entity_id else "chat"

        if action == "GET_WEATHER" or domain == "weather":
            return {
                "domain": "weather",
                "service": "get_weather",
                "entity_id": entity_id,
            }

        if action == "GET_SENSOR" or domain == "sensor":
            return {
                "domain": "sensor",
                "service": "get_sensor",
                "entity_id": entity_id,
            }

        if action == "GET_MEDIA_INFO":
            return {
                "domain": "media_player",
                "service": "get_media_info",
                "entity_id": entity_id,
            }

        if action in ("MEDIA_QUEUE", "MEDIA_TRANSFER", "MEDIA_CONTROL"):
            return {
                "domain": "media_player",
                "service": action.lower(),
                "entity_id": entity_id,
            }

        if action == "GET_CLIMATE":
            return {
                "domain": "climate",
                "service": "get_climate",
                "entity_id": entity_id,
            }

        if action == "SET_CLIMATE":
            return {
                "domain": "climate",
                "service": "set_climate",
                "entity_id": entity_id,
            }

        service = ACTION_SERVICE_MAP.get(action, "turn_on")

        action_data: dict[str, Any] = {
            "domain": domain,
            "service": service,
            "entity_id": entity_id,
        }
        if domain == "script":
            json_marker = cleaned.find(") {")
            if json_marker != -1:
                try:
                    template = json.loads(cleaned[json_marker + 2 :])
                    if isinstance(template, dict):
                        action_data["script_template"] = template
                except (json.JSONDecodeError, TypeError):
                    pass

        return action_data

    def _extract_light_attributes(
        self, raw_text: str, target_state: Any
    ) -> dict[str, Any]:
        """Extract brightness, color temp, and RGB color from user text if supported."""
        text_lower = _normalize_text(raw_text).lower()
        attrs: dict[str, Any] = {}
        supported_modes = set(
            target_state.attributes.get("supported_color_modes") or []
        )

        # Brightness percentage (e.g., "50%", "75 percent")
        pct_match = re.search(r"\b(100|[1-9]?\d)\s*(?:%|percent\b)", text_lower)
        if pct_match and (
            not supported_modes
            or supported_modes - {"onoff"}
        ):
            attrs["brightness_pct"] = int(pct_match.group(1))

        # Warm / cool white color temperature presets
        temp_matched = False
        if not supported_modes or "color_temp" in supported_modes:
            for phrase, kelvin in COLOR_TEMP_PRESETS_KELVIN.items():
                if re.search(rf"\b{re.escape(phrase)}\b", text_lower):
                    attrs["color_temp_kelvin"] = kelvin
                    temp_matched = True
                    break

        # Named RGB colors (skip "white" if a color-temp phrase already matched)
        color_modes = {"rgb", "rgbw", "rgbww", "hs", "xy"}
        if not temp_matched and (
            not supported_modes or bool(supported_modes & color_modes)
        ):
            for color_name, rgb in RGB_COLOR_PRESETS.items():
                if re.search(rf"\b{re.escape(color_name)}\b", text_lower):
                    attrs["rgb_color"] = list(rgb)
                    break

        return attrs

    def _scope_text_for_entity(
        self, user_text: str, entity_id: str, target_state: Any
    ) -> str:
        """Scope a compound command to the clause(s) targeting a specific entity."""
        normalized = _normalize_text(user_text)
        clauses = [
            c.strip()
            for c in re.split(
                r"\s*(?:,|;|\band\b|\bthen\b|\balso\b)\s*",
                normalized,
                flags=re.IGNORECASE,
            )
            if c.strip()
        ]
        if len(clauses) <= 1:
            return user_text

        ent_reg = er.async_get(self.hass)
        dev_reg = dr.async_get(self.hass)
        area_reg = ar.async_get(self.hass)
        area_name = self._get_entity_area_name(entity_id, ent_reg, dev_reg, area_reg)
        friendly = getattr(target_state, "name", "") or ""
        raw_label = f"{friendly} {area_name or ''} {entity_id.split('.', 1)[-1].replace('_', ' ')}"
        entity_tokens = {
            tok
            for tok in re.findall(r"[a-z0-9]+", _normalize_text(raw_label).lower())
            if len(tok) >= 2
        }
        if not entity_tokens:
            return user_text

        scores = [
            sum(1 for tok in entity_tokens if re.search(rf"\b{re.escape(tok)}\b", c.lower()))
            for c in clauses
        ]
        max_score = max(scores)
        if max_score == 0:
            return user_text

        selected = [
            c
            for c, s in zip(clauses, scores)
            if s == max_score or (s == 0 and re.search(r"\b(?:it|that)\b", c.lower()))
        ]
        return " ".join(selected) if selected else user_text

    async def _fetch_weather_context(self, entity_id: str) -> dict[str, Any]:
        """Collect current weather state and daily/hourly forecasts for an entity."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return {"error": f"Weather entity {entity_id} not found."}

        attr_keys = (
            "friendly_name",
            "temperature",
            "temperature_unit",
            "apparent_temperature",
            "humidity",
            "wind_speed",
            "wind_speed_unit",
            "wind_bearing",
            "precipitation_unit",
            "pressure",
            "pressure_unit",
            "visibility",
            "visibility_unit",
            "cloud_coverage",
        )
        current: dict[str, Any] = {"condition": state.state}
        for key in attr_keys:
            if key in state.attributes:
                current[key] = state.attributes[key]

        forecasts: dict[str, Any] = {}
        for forecast_type in ("daily", "hourly"):
            try:
                resp = await self.hass.services.async_call(
                    "weather",
                    "get_forecasts",
                    {"entity_id": entity_id, "type": forecast_type},
                    blocking=True,
                    return_response=True,
                )
                if isinstance(resp, dict):
                    entity_resp = resp.get(entity_id) or {}
                    items = entity_resp.get("forecast")
                    if isinstance(items, list) and items:
                        limit = 7 if forecast_type == "daily" else 24
                        forecasts[forecast_type] = items[:limit]
            except Exception as err:
                _LOGGER.debug(
                    "Could not fetch %s forecast for %s: %s",
                    forecast_type,
                    entity_id,
                    err,
                )

        return {
            "entity_id": entity_id,
            "current": current,
            "forecasts": forecasts,
        }

    def _fetch_sensor_context(self, entity_id: str) -> dict[str, Any]:
        """Collect current state and unit metadata for a temperature/humidity sensor."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return {"error": f"Sensor entity {entity_id} not found."}
        attrs = state.attributes or {}
        return {
            "entity_id": entity_id,
            "friendly_name": attrs.get("friendly_name", entity_id),
            "device_class": attrs.get("device_class"),
            "state": state.state,
            "unit_of_measurement": attrs.get("unit_of_measurement"),
        }

    def _fetch_media_info_context(self, entity_id: str) -> dict[str, Any]:
        """Collect current playback state and now-playing metadata for a media player."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return {"error": f"Media player {entity_id} not found."}
        attrs = state.attributes or {}
        info: dict[str, Any] = {
            "entity_id": entity_id,
            "friendly_name": attrs.get("friendly_name", entity_id),
            "state": state.state,
        }
        for key in (
            "media_title",
            "media_artist",
            "media_album_name",
            "media_channel",
            "media_content_type",
            "app_name",
            "source",
            "volume_level",
            "is_volume_muted",
            "shuffle",
            "repeat",
        ):
            if key in attrs and attrs[key] is not None:
                info[key] = attrs[key]
        return info

    def _fetch_climate_context(self, entity_id: str) -> dict[str, Any]:
        """Collect current thermostat state, target temperatures, and supported modes."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return {"error": f"Climate entity {entity_id} not found."}
        attrs = state.attributes or {}
        info: dict[str, Any] = {
            "entity_id": entity_id,
            "friendly_name": attrs.get("friendly_name", entity_id),
            "hvac_mode": state.state,
        }
        for key in (
            "current_temperature",
            "current_humidity",
            "temperature",
            "target_temp_high",
            "target_temp_low",
            "hvac_action",
            "hvac_modes",
            "preset_mode",
            "preset_modes",
            "fan_mode",
            "fan_modes",
            "min_temp",
            "max_temp",
        ):
            if key in attrs and attrs[key] is not None:
                info[key] = attrs[key]
        return info

    def _extract_climate_attributes(
        self, raw_text: str, target_state: Any
    ) -> dict[str, Any]:
        """Extract temperature, HVAC mode, preset mode, and fan mode from user text."""
        text_lower = _normalize_text(raw_text).lower()
        attrs = target_state.attributes or {}
        extracted: dict[str, Any] = {}

        # HVAC mode matching against entity's supported hvac_modes
        supported_hvac = [str(m).lower() for m in (attrs.get("hvac_modes") or [])]
        for phrase, mode in CLIMATE_HVAC_SYNONYMS.items():
            if re.search(rf"\b{re.escape(phrase)}\b", text_lower):
                if not supported_hvac or mode in supported_hvac:
                    extracted["hvac_mode"] = mode
                    break

        # Target temperature extraction (e.g., "72", "72 degrees", "21.5°C")
        temp_match = re.search(
            r"\b(-?\d+(?:\.\d+)?)\s*(?:°\s*[cf]|degrees?\b|deg\b)?", text_lower
        )
        if temp_match and (
            re.search(r"(?:to|at|set|temp|temperature|degrees?|°|heat|cool)", text_lower)
        ):
            temp_val = float(temp_match.group(1))
            min_temp = attrs.get("min_temp")
            max_temp = attrs.get("max_temp")
            if isinstance(min_temp, (int, float)) and temp_val < min_temp:
                temp_val = float(min_temp)
            if isinstance(max_temp, (int, float)) and temp_val > max_temp:
                temp_val = float(max_temp)
            extracted["temperature"] = (
                int(temp_val) if temp_val.is_integer() else temp_val
            )

        # Preset mode matching
        for preset in attrs.get("preset_modes") or []:
            preset_str = str(preset)
            if re.search(rf"\b{re.escape(preset_str.lower())}\b", text_lower):
                extracted["preset_mode"] = preset_str
                break

        # Fan mode matching
        for fan_mode in attrs.get("fan_modes") or []:
            fan_str = str(fan_mode)
            if re.search(rf"\bfan\s+{re.escape(fan_str.lower())}\b", text_lower):
                extracted["fan_mode"] = fan_str
                break

        return extracted

    async def _execute_climate_action(
        self,
        session: aiohttp.ClientSession,
        entity_id: str,
        target_state: Any,
        user_text: str,
        room_context: str,
        device_context: str,
        sys2_prompt: str,
    ) -> dict[str, Any]:
        """Execute thermostat temperature/mode changes validated against entity capabilities."""
        climate_params = self._extract_climate_attributes(user_text, target_state)
        if not climate_params:
            attrs = target_state.attributes or {}
            climate_sys2_prompt = (
                f"{sys2_prompt}\n\n"
                "Extract thermostat control parameters from the user's command. "
                "Only use values supported by the entity's capabilities. "
                'Reply ONLY with valid JSON: {"hvac_mode": str|null, "temperature": number|null, "preset_mode": str|null, "fan_mode": str|null}.'
            )
            climate_sys2_user = (
                f'Room: "{room_context}"\n'
                f'Device: "{device_context}"\n'
                f'User Command: "{user_text}"\n'
                f"Climate Entity: {entity_id}\n"
                f"Capabilities: {json.dumps({'hvac_modes': attrs.get('hvac_modes'), 'min_temp': attrs.get('min_temp'), 'max_temp': attrs.get('max_temp'), 'preset_modes': attrs.get('preset_modes'), 'fan_modes': attrs.get('fan_modes')})}"
            )
            try:
                raw = await self._call_llm(
                    session,
                    self.config_data.get("sys2_provider"),
                    self.config_data.get("sys2_model"),
                    climate_sys2_prompt,
                    climate_sys2_user,
                )
                parsed = self._parse_json_object(raw)
                for key in ("hvac_mode", "temperature", "preset_mode", "fan_mode"):
                    if parsed.get(key) is not None:
                        climate_params[key] = parsed[key]
            except Exception as err:
                _LOGGER.warning("System 2 climate extraction failed for %s: %s", entity_id, err)
                return {"status": "error", "message": f"Could not determine climate settings: {err}"}

        if not climate_params:
            return {"status": "error", "message": "No thermostat temperature or mode specified."}

        executed: list[str] = []
        try:
            if "hvac_mode" in climate_params:
                await self.hass.services.async_call(
                    "climate",
                    "set_hvac_mode",
                    {"entity_id": entity_id, "hvac_mode": climate_params["hvac_mode"]},
                    blocking=True,
                )
                executed.append(f"set_hvac_mode={climate_params['hvac_mode']}")
            if "temperature" in climate_params:
                await self.hass.services.async_call(
                    "climate",
                    "set_temperature",
                    {"entity_id": entity_id, "temperature": climate_params["temperature"]},
                    blocking=True,
                )
                executed.append(f"set_temperature={climate_params['temperature']}")
            if "preset_mode" in climate_params:
                await self.hass.services.async_call(
                    "climate",
                    "set_preset_mode",
                    {"entity_id": entity_id, "preset_mode": climate_params["preset_mode"]},
                    blocking=True,
                )
                executed.append(f"set_preset_mode={climate_params['preset_mode']}")
            if "fan_mode" in climate_params:
                await self.hass.services.async_call(
                    "climate",
                    "set_fan_mode",
                    {"entity_id": entity_id, "fan_mode": climate_params["fan_mode"]},
                    blocking=True,
                )
                executed.append(f"set_fan_mode={climate_params['fan_mode']}")
        except Exception as err:
            _LOGGER.warning("Climate service call failed for %s: %s", entity_id, err)
            return {"status": "error", "message": str(err)}

        return {
            "status": "success",
            "action": f"set_climate {entity_id} ({', '.join(executed)})",
            "details": climate_params,
        }

    async def _execute_media_action(
        self,
        session: aiohttp.ClientSession,
        service_action: str,
        entity_id: str,
        user_text: str,
        room_context: str,
        device_context: str,
        sys2_prompt: str,
        allowed_entries: set[tuple[str, str]],
        all_descriptions: dict[str, Any],
    ) -> dict[str, Any]:
        """Resolve and execute media_control, media_queue, or media_transfer via System 2 JSON."""
        use_ma = bool(self.config_data.get("use_music_assistant", False))
        allowed_media_players = sorted(
            {
                eid
                for _, eid in allowed_entries
                if eid.startswith("media_player.") and eid != entity_id
            }
        )
        media_sys2_prompt = (
            f"{sys2_prompt}\n\n"
            "Determine the exact media player action and parameters from the user's command. "
            "Valid actions: play, pause, next, previous, add_to_queue, remove_from_queue, transfer. "
            "Only use add_to_queue, remove_from_queue, or transfer when Music Assistant is enabled. "
            "For transfer, target_entity_id MUST be one of the Allowed Transfer Targets. "
            'Reply ONLY with valid JSON: {"action": str, "query": str|null, "target_entity_id": str|null}.'
        )
        media_sys2_user = (
            f'Room: "{room_context}"\n'
            f'Device: "{device_context}"\n'
            f'User Command: "{user_text}"\n'
            f"Source Media Player: {entity_id}\n"
            f"Requested Mode: {service_action}\n"
            f"Music Assistant Enabled: {use_ma}\n"
            f"Allowed Transfer Targets: {json.dumps(allowed_media_players)}"
        )

        try:
            raw = await self._call_llm(
                session,
                self.config_data.get("sys2_provider"),
                self.config_data.get("sys2_model"),
                media_sys2_prompt,
                media_sys2_user,
            )
            parsed = self._parse_json_object(raw)
        except Exception as err:
            _LOGGER.warning("System 2 media action error for %s: %s", entity_id, err)
            return {"status": "error", "message": f"Could not resolve media action: {err}"}

        sub_action = str(parsed.get("action") or "").strip().lower()
        query = str(parsed.get("query") or "").strip()
        target_eid = str(parsed.get("target_entity_id") or "").strip()

        simple_map = {
            "play": "media_play",
            "pause": "media_pause",
            "next": "media_next_track",
            "previous": "media_previous_track",
        }
        try:
            if sub_action in simple_map:
                svc = simple_map[sub_action]
                await self.hass.services.async_call(
                    "media_player", svc, {"entity_id": entity_id}, blocking=True
                )
                return {"status": "success", "action": f"{svc} {entity_id}"}

            if sub_action == "transfer":
                if not use_ma:
                    return {"status": "error", "message": "Music Assistant is not enabled."}
                if target_eid not in allowed_media_players:
                    return {
                        "status": "error",
                        "message": f"Transfer target {target_eid or 'none'} is not allowed or exposed.",
                    }
                ma_services = all_descriptions.get("music_assistant", {})
                if "transfer_queue" in ma_services or not ma_services:
                    await self.hass.services.async_call(
                        "music_assistant",
                        "transfer_queue",
                        {"entity_id": target_eid, "source_player": entity_id},
                        blocking=True,
                    )
                    return {
                        "status": "success",
                        "action": f"transfer_queue {entity_id} -> {target_eid}",
                    }
                return {"status": "error", "message": "music_assistant.transfer_queue service is unavailable."}

            if sub_action == "add_to_queue":
                if not query:
                    return {"status": "error", "message": "No song or media query specified to add to queue."}
                ma_services = all_descriptions.get("music_assistant", {})
                if use_ma and "play_media" in ma_services:
                    await self.hass.services.async_call(
                        "music_assistant",
                        "play_media",
                        {"entity_id": entity_id, "media_id": query, "enqueue": "add"},
                        blocking=True,
                    )
                else:
                    await self.hass.services.async_call(
                        "media_player",
                        "play_media",
                        {
                            "entity_id": entity_id,
                            "media_content_id": query,
                            "media_content_type": "music",
                            "enqueue": "add",
                        },
                        blocking=True,
                    )
                return {"status": "success", "action": f"add_to_queue '{query}' on {entity_id}"}

            if sub_action == "remove_from_queue":
                ma_services = all_descriptions.get("music_assistant", {})
                if use_ma and "remove_queue_item" in ma_services and query:
                    await self.hass.services.async_call(
                        "music_assistant",
                        "remove_queue_item",
                        {"entity_id": entity_id, "media_id": query},
                        blocking=True,
                    )
                    return {"status": "success", "action": f"remove_from_queue '{query}' on {entity_id}"}
                await self.hass.services.async_call(
                    "media_player",
                    "clear_playlist",
                    {"entity_id": entity_id},
                    blocking=True,
                )
                return {"status": "success", "action": f"clear_playlist {entity_id}"}

            return {"status": "error", "message": f"Unsupported media action: {sub_action}"}
        except Exception as err:
            _LOGGER.warning("Media action %s failed for %s: %s", sub_action, entity_id, err)
            return {"status": "error", "message": str(err)}

    async def _execute_single_decision(
        self,
        session: aiohttp.ClientSession,
        action_data: dict[str, Any],
        decision: str,
        user_text: str,
        room_context: str,
        device_context: str,
        sys2_prompt: str,
        allowed_entries: set[tuple[str, str]],
        all_descriptions: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute one validated System 1 decision and return a structured turn result."""
        domain = action_data.get("domain")
        service = action_data.get("service")
        entity_id = action_data.get("entity_id")
        script_descriptions = all_descriptions.get("script", {})

        # Parameterized script
        if domain == "script" and "script_template" in action_data:
            if ("EXECUTE", entity_id) not in allowed_entries:
                return {"kind": "error", "error": f"Device {entity_id} was not found."}
            target_state = self.hass.states.get(entity_id) if entity_id else None
            if target_state is None or target_state.state in ("unavailable", "unknown"):
                return {"kind": "error", "error": f"Target script {entity_id} is unavailable."}

            script_fields = self._get_script_fields(script_descriptions, entity_id)
            field_details: dict[str, dict[str, Any]] = {}
            for fname, finfo in script_fields.items():
                detail: dict[str, Any] = {}
                for meta_key in ("description", "example", "required", "default"):
                    if meta_key in finfo:
                        detail[meta_key] = finfo[meta_key]
                field_details[fname] = detail

            param_sys2_prompt = (
                f"{sys2_prompt}\n\n"
                "You must fill the script parameters from the user's command and context. "
                "Leave optional parameters as an empty string if the user did not specify them. "
                'Reply ONLY with valid JSON: {"parameters": {...}, "reply": "<single-sentence spoken reply>"}.'
            )
            param_sys2_user = (
                f'Room: "{room_context}"\n'
                f'Device: "{device_context}"\n'
                f'User Command: "{user_text}"\n'
                f"Script Entity: {entity_id}\n"
                f"Parameter Template: {json.dumps(action_data['script_template'])}\n"
                f"Field Details: {json.dumps(field_details)}"
            )
            try:
                raw_sys2 = await self._call_llm(
                    session,
                    self.config_data.get("sys2_provider"),
                    self.config_data.get("sys2_model"),
                    param_sys2_prompt,
                    param_sys2_user,
                )
                parsed = self._parse_json_object(raw_sys2)
                raw_params = parsed.get("parameters")
                if not isinstance(raw_params, dict):
                    raw_params = {}
                spoken_reply = str(parsed.get("reply") or "").strip()
            except Exception as err:
                _LOGGER.error("System 2 script parameter error: %s", err)
                return {
                    "kind": "error",
                    "error": "I could not determine the parameters for that script.",
                }

            variables: dict[str, Any] = {}
            for key, val in raw_params.items():
                is_required = bool(script_fields.get(key, {}).get("required"))
                if val not in (None, "") or is_required:
                    variables[key] = val

            try:
                await self.hass.services.async_call(
                    "script",
                    "turn_on",
                    {"entity_id": entity_id, "variables": variables},
                    blocking=True,
                )
                return {
                    "kind": "script",
                    "action_state": {"status": "success", "action": f"script.turn_on {entity_id}"},
                    "direct_reply": spoken_reply or "Done.",
                }
            except Exception as err:
                _LOGGER.warning("Parameterized script call failed for %s: %s", entity_id, err)
                return {
                    "kind": "script",
                    "action_state": {"status": "error", "message": str(err)},
                    "direct_reply": f"Sorry, I couldn't run that script: {err}",
                }

        # Read-only queries (weather, sensor, media_info, climate_info)
        if domain == "weather":
            target_state = self.hass.states.get(entity_id) if entity_id else None
            if target_state is None or target_state.state in ("unavailable", "unknown"):
                data = {"error": f"Weather entity {entity_id} is unavailable."}
            else:
                data = await self._fetch_weather_context(entity_id)
            return {"kind": "weather", "data": data, "decision": decision}

        if domain == "sensor":
            target_state = self.hass.states.get(entity_id) if entity_id else None
            if target_state is None or target_state.state in ("unavailable", "unknown"):
                data = {"error": f"Sensor entity {entity_id} is unavailable."}
            else:
                data = self._fetch_sensor_context(entity_id)
            return {"kind": "sensor", "data": data, "decision": decision}

        if domain == "media_player" and service == "get_media_info":
            target_state = self.hass.states.get(entity_id) if entity_id else None
            if target_state is None or target_state.state in ("unavailable", "unknown"):
                data = {"error": f"Media player {entity_id} is unavailable."}
            else:
                data = self._fetch_media_info_context(entity_id)
            return {"kind": "media_info", "data": data, "decision": decision}

        if domain == "climate" and service == "get_climate":
            target_state = self.hass.states.get(entity_id) if entity_id else None
            if target_state is None or target_state.state in ("unavailable", "unknown"):
                data = {"error": f"Climate entity {entity_id} is unavailable."}
            else:
                data = self._fetch_climate_context(entity_id)
            return {"kind": "climate_info", "data": data, "decision": decision}

        # Standard & advanced device actions
        target_state = self.hass.states.get(entity_id) if entity_id else None
        if target_state is None or target_state.state in ("unavailable", "unknown"):
            _LOGGER.warning("Skipping service call; %s is unavailable", entity_id)
            return {
                "kind": "action",
                "action_state": {
                    "status": "error",
                    "message": f"Target entity {entity_id} is unavailable.",
                },
                "decision": decision,
            }

        if domain == "climate" and service == "set_climate":
            scoped_text = self._scope_text_for_entity(user_text, entity_id, target_state)
            action_state = await self._execute_climate_action(
                session,
                entity_id,
                target_state,
                scoped_text,
                room_context,
                device_context,
                sys2_prompt,
            )
            return {"kind": "action", "action_state": action_state, "decision": decision}

        if domain == "media_player" and service in (
            "media_control",
            "media_queue",
            "media_transfer",
        ):
            action_state = await self._execute_media_action(
                session,
                service,
                entity_id,
                user_text,
                room_context,
                device_context,
                sys2_prompt,
                allowed_entries,
                all_descriptions,
            )
            return {"kind": "action", "action_state": action_state, "decision": decision}

        service_data: dict[str, Any] = {}
        if entity_id and str(entity_id).lower() != "none":
            service_data["entity_id"] = entity_id

        if domain == "light":
            scoped_text = self._scope_text_for_entity(user_text, entity_id, target_state)
            light_attrs = self._extract_light_attributes(
                scoped_text, target_state
            )
            if light_attrs:
                if service == "turn_off" and not re.search(r"\boff\b", scoped_text.lower()):
                    service = "turn_on"
                if service == "turn_on":
                    service_data.update(light_attrs)

        try:
            await self.hass.services.async_call(
                domain, service, service_data, blocking=True
            )
            action_state = {"status": "success", "action": f"{service} {entity_id}"}
        except Exception as err:
            _LOGGER.warning(
                "Service call %s.%s failed for %s: %s", domain, service, entity_id, err
            )
            action_state = {"status": "error", "message": str(err)}

        return {"kind": "action", "action_state": action_state, "decision": decision}

    async def async_process(
        self, user_input: conversation.ConversationInput
    ) -> conversation.ConversationResult:
        """Process a user conversation turn."""
        session = async_get_clientsession(self.hass)
        intent_response = intent.IntentResponse(language=user_input.language)

        device_context, room_context = self._resolve_device_context(
            user_input.device_id
        )
        try:
            all_descriptions = await service_helper.async_get_all_descriptions(
                self.hass
            )
            script_descriptions = all_descriptions.get("script", {})
        except Exception as err:
            _LOGGER.debug("Failed to load service descriptions: %s", err)
            all_descriptions = {}
            script_descriptions = {}

        choices_array = self._build_choices_array(
            room_context, user_input.text, script_descriptions
        )
        allowed_entries = self._extract_allowed_entries(choices_array)

        sys1_template = self.config_data.get("sys1_prompt", self.default_sys1)
        sys1_prompt = _format_system_prompt(sys1_template, room_context, device_context)
        current_time = datetime.datetime.now().strftime("%I:%M %p on %A, %B %d")
        sys2_template = self.config_data.get("sys2_prompt", self.default_sys2)
        sys2_prompt = _format_system_prompt(
            sys2_template, room_context, device_context, current_time=current_time
        )
        location_prefix = _format_location_lines(room_context, device_context)

        multi_mode = self.config_data.get("multi_action_mode", DEFAULT_MULTI_ACTION_MODE)
        if multi_mode == "single":
            max_turns = 1
        elif multi_mode == "until_done":
            max_turns = MAX_UNTIL_DONE_SAFETY_TURNS
        else:
            max_turns = max(
                1, int(self.config_data.get("max_action_turns", DEFAULT_MAX_ACTION_TURNS))
            )

        turn_results: list[dict[str, Any]] = []
        executed_pairs: set[tuple[str, str]] = set()
        is_chat = False

        for turn_idx in range(max_turns):
            if turn_idx == 0:
                turn_choices = choices_array
                turn_user_prompt = f'{location_prefix}Command: "{user_input.text}"'
            else:
                turn_choices = ["DONE"] + [
                    c
                    for c in choices_array
                    if c != "CHAT"
                    and tuple(c.split(" ", 2)[:2]) not in executed_pairs
                ]
                if len(turn_choices) <= 1:
                    break
                turn_user_prompt = (
                    f"{location_prefix}"
                    f'Command: "{user_input.text}"\n'
                    f"Completed Actions: {json.dumps(turn_results)}\n"
                    "Select the next remaining action, or DONE if all requested actions are complete."
                )

            try:
                decision = await self._call_llm(
                    session,
                    self.config_data.get("sys1_provider"),
                    self.config_data.get("sys1_model"),
                    sys1_prompt,
                    turn_user_prompt,
                    choices_list=turn_choices,
                )
                if (
                    raw_choice := decision.strip()
                ) and raw_choice.upper() not in ("CHAT", "DONE") and ")" in raw_choice:
                    trailing = raw_choice.split(")", 1)[1].strip()
                    if trailing and not trailing.startswith("{"):
                        _LOGGER.warning(
                            "System 1 (%s model '%s') included unexpected trailing text "
                            "after choice on turn %s: %r. Only the leading action/entity "
                            "was parsed; enable Structured Output to prevent rambling.",
                            self.config_data.get("sys1_provider"),
                            self.config_data.get("sys1_model"),
                            turn_idx + 1,
                            raw_choice[:200],
                        )
                _LOGGER.debug(
                    "System 1 (%s/%s) turn %s decision for %r (choices=%s): %s",
                    self.config_data.get("sys1_provider"),
                    self.config_data.get("sys1_model"),
                    turn_idx + 1,
                    user_input.text,
                    len(turn_choices),
                    decision,
                )
                action_data = self._parse_decision(
                    decision, user_input.text, allowed_entries=allowed_entries
                )
            except Exception as err:
                _LOGGER.error(
                    "System 1 Error (%s model '%s', turn %s, command=%r): %s",
                    self.config_data.get("sys1_provider"),
                    self.config_data.get("sys1_model"),
                    turn_idx + 1,
                    user_input.text,
                    err,
                )
                if not turn_results:
                    intent_response.async_set_speech(ERROR_SPEECH)
                    return conversation.ConversationResult(
                        response=intent_response,
                        conversation_id=user_input.conversation_id,
                    )
                break

            domain = action_data.get("domain")
            entity_id = action_data.get("entity_id")

            if action_data.get("rejected") or domain == "not_found":
                if not turn_results:
                    not_found_msg = (
                        f"Device {entity_id} was not found."
                        if entity_id and str(entity_id).lower() != "none"
                        else "I could not find that device."
                    )
                    intent_response.async_set_speech(not_found_msg)
                    return conversation.ConversationResult(
                        response=intent_response,
                        conversation_id=user_input.conversation_id,
                    )
                turn_results.append(
                    {
                        "kind": "action",
                        "action_state": {
                            "status": "error",
                            "message": f"Device {entity_id} was not found.",
                        },
                        "decision": decision,
                    }
                )
                break

            if domain == "done":
                break

            if domain == "chat":
                if turn_idx == 0:
                    is_chat = True
                    _LOGGER.info(
                        "System 1 (%s/%s) routed command %r to CHAT "
                        "(room=%r, device=%r, offered_choices=%s).",
                        self.config_data.get("sys1_provider"),
                        self.config_data.get("sys1_model"),
                        user_input.text,
                        room_context,
                        device_context,
                        len(turn_choices),
                    )
                break

            parts = decision.strip().split(" ", 2)
            if len(parts) >= 2:
                executed_pairs.add((parts[0].upper(), parts[1]))

            result = await self._execute_single_decision(
                session,
                action_data,
                decision,
                user_input.text,
                room_context,
                device_context,
                sys2_prompt,
                allowed_entries,
                all_descriptions,
            )
            turn_results.append(result)

            # Parameterized scripts already produce a direct System 2 reply when single-turn.
            if result.get("kind") == "script" and max_turns == 1:
                direct_reply = (result.get("direct_reply") or "").strip()
                if not direct_reply:
                    if (result.get("action_state") or {}).get("status") == "error":
                        _LOGGER.error(
                            "Script turn failed without a reply for command %r: %s",
                            user_input.text,
                            result.get("action_state"),
                        )
                        direct_reply = ERROR_SPEECH
                    else:
                        direct_reply = "Done."
                intent_response.async_set_speech(direct_reply)
                return conversation.ConversationResult(
                    response=intent_response,
                    conversation_id=user_input.conversation_id,
                )

        if is_chat or not turn_results:
            sys2_user = f'{location_prefix}Question: "{user_input.text}"'
        elif len(turn_results) == 1:
            single = turn_results[0]
            kind = single.get("kind")
            if kind == "script" and single.get("direct_reply"):
                intent_response.async_set_speech(single["direct_reply"])
                return conversation.ConversationResult(
                    response=intent_response,
                    conversation_id=user_input.conversation_id,
                )
            if kind == "weather":
                sys2_user = (
                    f"{location_prefix}"
                    f'User Question: "{user_input.text}"\n'
                    f"Weather Data: {json.dumps(single['data'])}"
                )
            elif kind == "sensor":
                sys2_user = (
                    f"{location_prefix}"
                    f'User Question: "{user_input.text}"\n'
                    f"Sensor Data: {json.dumps(single['data'])}"
                )
            elif kind == "media_info":
                sys2_user = (
                    f"{location_prefix}"
                    f'User Question: "{user_input.text}"\n'
                    f"Media Player Data: {json.dumps(single['data'])}"
                )
            elif kind == "climate_info":
                sys2_user = (
                    f"{location_prefix}"
                    f'User Question: "{user_input.text}"\n'
                    f"Climate Data: {json.dumps(single['data'])}"
                )
            else:
                sys2_user = (
                    f"{location_prefix}"
                    f'User Command: "{user_input.text}"\n'
                    f"Action State: {json.dumps(single.get('action_state', {}))}\n"
                    f"Decision Array Output: {single.get('decision', '')}"
                )
        else:
            sys2_user = (
                f"{location_prefix}"
                f'User Command: "{user_input.text}"\n'
                f"Multi-Action Results: {json.dumps(turn_results)}"
            )

        llm_api: llm.APIInstance | None = None
        if is_chat or not turn_results:
            llm_api_ids = self.config_data.get(CONF_LLM_HASS_API) or []
            if isinstance(llm_api_ids, str):
                llm_api_ids = [llm_api_ids]
            if llm_api_ids:
                llm_context = llm.LLMContext(
                    platform="system_1_2_dual_ai",
                    context=getattr(user_input, "context", None),
                    language=user_input.language,
                    assistant=conversation.DOMAIN,
                    device_id=user_input.device_id,
                    agent_id=getattr(self, "entity_id", None),
                )
                try:
                    llm_api = await llm.async_get_api(
                        self.hass, llm_api_ids, llm_context
                    )
                    _LOGGER.debug(
                        "Loaded System 2 LLM/MCP APIs %s (%s tool(s)) for CHAT turn.",
                        llm_api_ids,
                        len(getattr(llm_api, "tools", None) or []),
                    )
                except HomeAssistantError as err:
                    _LOGGER.warning(
                        "Failed to load configured System 2 LLM/MCP APIs %s: %s. "
                        "Verify those integrations are enabled in Home Assistant.",
                        llm_api_ids,
                        err,
                    )

        if is_chat or not turn_results:
            chat_guard = (
                NO_ACTION_CHAT_TOOLS_GUARD
                if llm_api is not None and getattr(llm_api, "tools", None)
                else NO_ACTION_NO_TOOLS_GUARD
            )
            sys2_prompt = f"{sys2_prompt}\n\n{chat_guard}"

        call_kwargs: dict[str, Any] = {"llm_api": llm_api} if llm_api is not None else {}
        try:
            spoken_reply = await self._call_llm(
                session,
                self.config_data.get("sys2_provider"),
                self.config_data.get("sys2_model"),
                sys2_prompt,
                sys2_user,
                **call_kwargs,
            )
        except Exception as err:
            _LOGGER.error(
                "System 2 Error (%s model '%s', is_chat=%s, tools_loaded=%s, command=%r): %s",
                self.config_data.get("sys2_provider"),
                self.config_data.get("sys2_model"),
                is_chat,
                bool(llm_api is not None and getattr(llm_api, "tools", None)),
                user_input.text,
                err,
            )
            spoken_reply = (
                ERROR_SPEECH
                if (is_chat or not turn_results)
                else "Action completed, but the reply generator failed."
            )

        intent_response.async_set_speech(spoken_reply)
        return conversation.ConversationResult(
            response=intent_response, conversation_id=user_input.conversation_id
        )
