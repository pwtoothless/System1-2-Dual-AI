"""Config flow for System 1 & 2 Dual AI integration."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_API_KEY, CONF_NAME, CONF_URL
from homeassistant.core import callback
from homeassistant.helpers import llm, selector

try:
    from homeassistant.const import CONF_LLM_HASS_API
except ImportError:  # pragma: no cover - fallback for older HA or stubs
    CONF_LLM_HASS_API = "llm_hass_api"

DOMAIN = "system_1_2_dual_ai"
DEFAULT_NAME = "System 1 & 2 Dual AI"

PROVIDERS = ["Ollama", "LM Studio", "OpenRouter"]
CONF_LM_STUDIO_URL = "lm_studio_url"
CONF_SYS1_STRUCTURED_OUTPUT = "sys1_structured_output"

DEFAULT_OLLAMA_URL = "http://localhost:11434/api/generate"
DEFAULT_LM_STUDIO_URL = "http://localhost:1234/v1/chat/completions"
DEFAULT_EXPOSED_ONLY = True
DEFAULT_GRANULARITY = "full"
DEFAULT_MULTI_ACTION_MODE = "max_turns"
DEFAULT_MAX_ACTION_TURNS = 3
DEFAULT_USE_MUSIC_ASSISTANT = False
DEFAULT_SYS1_STRUCTURED_OUTPUT = True

GRANULARITY_OPTIONS = [
    selector.SelectOptionDict(
        value="full",
        label="Full (On / Off / Toggle) — Recommended for ≤ 80 devices",
    ),
    selector.SelectOptionDict(
        value="compact",
        label="Compact (On / Off) — Recommended for 81–125 devices",
    ),
    selector.SelectOptionDict(
        value="state_aware",
        label="Minimal (State-aware single action) — Recommended for 126–254 devices",
    ),
]
MULTI_ACTION_MODE_OPTIONS = [
    selector.SelectOptionDict(
        value="single",
        label="Single Action (1 System 1 turn)",
    ),
    selector.SelectOptionDict(
        value="max_turns",
        label="Multi-Action (Up to Max Turns)",
    ),
    selector.SelectOptionDict(
        value="until_done",
        label="Multi-Action (Loop until DONE)",
    ),
]
DEFAULT_SYS1 = (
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
DEFAULT_SYS2 = (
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


def _get_hass_api_options(hass: Any) -> list[selector.SelectOptionDict]:
    """Dynamically discover all registered Home Assistant LLM / MCP APIs."""
    if hass is None:
        return []
    return [
        selector.SelectOptionDict(value=api.id, label=api.name)
        for api in llm.async_get_apis(hass)
    ]


def _get_media_player_options(hass: Any) -> list[selector.SelectOptionDict]:
    """Discover available media_player entities for optional Music Assistant selection."""
    if hass is None or not hasattr(hass, "states"):
        return []
    options: list[selector.SelectOptionDict] = []
    for state in hass.states.async_all():
        if getattr(state, "domain", None) == "media_player":
            friendly = getattr(state, "name", state.entity_id)
            options.append(
                selector.SelectOptionDict(
                    value=state.entity_id,
                    label=f"{friendly} ({state.entity_id})",
                )
            )
    return options


def _normalize_hub_name(raw_name: Any) -> str:
    """Return a trimmed hub name, falling back to the default integration title."""
    if isinstance(raw_name, str):
        cleaned = raw_name.strip()
        if cleaned:
            return cleaned
    return DEFAULT_NAME


def _validate_models_input(
    providers: dict[str, Any], user_input: dict[str, Any]
) -> dict[str, str]:
    """Validate provider-specific configuration fields."""
    errors: dict[str, str] = {}
    selected = {providers.get("sys1_provider"), providers.get("sys2_provider")}

    if "OpenRouter" in selected and not user_input.get(CONF_API_KEY, "").strip():
        errors[CONF_API_KEY] = "missing_api_key"

    if "Ollama" in selected:
        url = user_input.get(CONF_URL, "").strip()
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            errors[CONF_URL] = "invalid_url"

    if "LM Studio" in selected:
        lm_url = user_input.get(CONF_LM_STUDIO_URL, "").strip()
        parsed = urlparse(lm_url)
        if not parsed.scheme or not parsed.netloc:
            errors[CONF_LM_STUDIO_URL] = "invalid_lm_studio_url"

    return errors


class System12DualAIConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for System 1 & 2 Dual AI."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self.providers: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> System12DualAIOptionsFlow:
        """Return the options flow handler."""
        return System12DualAIOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial provider selection step."""
        if user_input is not None:
            self.providers = user_input
            return await self.async_step_models()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_NAME, default=DEFAULT_NAME): str,
                    vol.Required("sys1_provider", default="Ollama"): vol.In(PROVIDERS),
                    vol.Required("sys2_provider", default="OpenRouter"): vol.In(
                        PROVIDERS
                    ),
                }
            ),
        )

    async def async_step_models(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the model and credential configuration step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_models_input(self.providers, user_input)
            if not errors:
                hub_name = _normalize_hub_name(self.providers.get(CONF_NAME))
                entry_data = {**self.providers, **user_input, CONF_NAME: hub_name}
                entry_data.setdefault(CONF_LLM_HASS_API, [])
                entry_data.setdefault("music_assistant_players", [])
                return self.async_create_entry(
                    title=hub_name,
                    data=entry_data,
                )

        schema: dict[Any, Any] = {
            vol.Required("sys1_model", default="tev1-4b-decision"): str,
            vol.Optional("sys1_prompt", default=DEFAULT_SYS1): selector.TextSelector(
                selector.TextSelectorConfig(multiline=True)
            ),
            vol.Optional(
                CONF_SYS1_STRUCTURED_OUTPUT,
                default=DEFAULT_SYS1_STRUCTURED_OUTPUT,
            ): bool,
            vol.Required("sys2_model", default="anthropic/claude-3.5-sonnet"): str,
            vol.Optional("sys2_prompt", default=DEFAULT_SYS2): selector.TextSelector(
                selector.TextSelectorConfig(multiline=True)
            ),
            vol.Optional("exposed_only", default=DEFAULT_EXPOSED_ONLY): bool,
            vol.Required(
                "control_granularity", default=DEFAULT_GRANULARITY
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=GRANULARITY_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                "multi_action_mode", default=DEFAULT_MULTI_ACTION_MODE
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=MULTI_ACTION_MODE_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                "max_action_turns", default=DEFAULT_MAX_ACTION_TURNS
            ): vol.In([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]),
            vol.Optional(
                "use_music_assistant", default=DEFAULT_USE_MUSIC_ASSISTANT
            ): bool,
        }

        media_players = _get_media_player_options(self.hass)
        if media_players:
            schema[vol.Optional("music_assistant_players", default=[])] = (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=media_players,
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            )

        hass_apis = _get_hass_api_options(self.hass)
        if hass_apis:
            schema[vol.Optional(CONF_LLM_HASS_API, default=[])] = (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=hass_apis,
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            )

        selected = {self.providers["sys1_provider"], self.providers["sys2_provider"]}
        if "OpenRouter" in selected:
            schema[vol.Required(CONF_API_KEY, default="")] = selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            )
        if "Ollama" in selected:
            schema[vol.Required(CONF_URL, default=DEFAULT_OLLAMA_URL)] = str
        if "LM Studio" in selected:
            schema[vol.Required(CONF_LM_STUDIO_URL, default=DEFAULT_LM_STUDIO_URL)] = str

        return self.async_show_form(
            step_id="models",
            data_schema=vol.Schema(schema),
            errors=errors,
        )


class System12DualAIOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow for System 1 & 2 Dual AI."""

    def __init__(self) -> None:
        """Initialize the options flow."""
        self.providers: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial provider selection step."""
        if user_input is not None:
            self.providers = user_input
            return await self.async_step_models()

        opts = self.config_entry.options
        data = self.config_entry.data
        current_name = _normalize_hub_name(
            getattr(self.config_entry, "title", None)
            or opts.get(CONF_NAME, data.get(CONF_NAME, DEFAULT_NAME))
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_NAME, default=current_name): str,
                    vol.Required(
                        "sys1_provider",
                        default=opts.get(
                            "sys1_provider", data.get("sys1_provider", "Ollama")
                        ),
                    ): vol.In(PROVIDERS),
                    vol.Required(
                        "sys2_provider",
                        default=opts.get(
                            "sys2_provider", data.get("sys2_provider", "OpenRouter")
                        ),
                    ): vol.In(PROVIDERS),
                }
            ),
        )

    async def async_step_models(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the model and credential configuration step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate_models_input(self.providers, user_input)
            if not errors:
                hub_name = _normalize_hub_name(
                    self.providers.get(
                        CONF_NAME,
                        getattr(self.config_entry, "title", None),
                    )
                )
                new_options = {**self.providers, **user_input, CONF_NAME: hub_name}
                new_options.setdefault(CONF_LLM_HASS_API, [])
                new_options.setdefault("music_assistant_players", [])
                if (
                    self.hass is not None
                    and getattr(self.config_entry, "title", None) != hub_name
                ):
                    self.hass.config_entries.async_update_entry(
                        self.config_entry,
                        title=hub_name,
                    )
                return self.async_create_entry(
                    title="",
                    data=new_options,
                )

        opts = self.config_entry.options
        data = self.config_entry.data

        schema: dict[Any, Any] = {
            vol.Required(
                "sys1_model",
                default=opts.get("sys1_model", data.get("sys1_model", "tev1-4b-decision")),
            ): str,
            vol.Optional(
                "sys1_prompt",
                default=opts.get("sys1_prompt", data.get("sys1_prompt", DEFAULT_SYS1)),
            ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            vol.Optional(
                CONF_SYS1_STRUCTURED_OUTPUT,
                default=opts.get(
                    CONF_SYS1_STRUCTURED_OUTPUT,
                    data.get(
                        CONF_SYS1_STRUCTURED_OUTPUT,
                        DEFAULT_SYS1_STRUCTURED_OUTPUT,
                    ),
                ),
            ): bool,
            vol.Required(
                "sys2_model",
                default=opts.get(
                    "sys2_model", data.get("sys2_model", "anthropic/claude-3.5-sonnet")
                ),
            ): str,
            vol.Optional(
                "sys2_prompt",
                default=opts.get("sys2_prompt", data.get("sys2_prompt", DEFAULT_SYS2)),
            ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            vol.Optional(
                "exposed_only",
                default=opts.get(
                    "exposed_only", data.get("exposed_only", DEFAULT_EXPOSED_ONLY)
                ),
            ): bool,
            vol.Required(
                "control_granularity",
                default=opts.get(
                    "control_granularity",
                    data.get("control_granularity", DEFAULT_GRANULARITY),
                ),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=GRANULARITY_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                "multi_action_mode",
                default=opts.get(
                    "multi_action_mode",
                    data.get("multi_action_mode", DEFAULT_MULTI_ACTION_MODE),
                ),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=MULTI_ACTION_MODE_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                "max_action_turns",
                default=opts.get(
                    "max_action_turns",
                    data.get("max_action_turns", DEFAULT_MAX_ACTION_TURNS),
                ),
            ): vol.In([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]),
            vol.Optional(
                "use_music_assistant",
                default=opts.get(
                    "use_music_assistant",
                    data.get("use_music_assistant", DEFAULT_USE_MUSIC_ASSISTANT),
                ),
            ): bool,
        }

        media_players = _get_media_player_options(self.hass)
        valid_mp_ids = {mp["value"] for mp in media_players}
        raw_mps = opts.get(
            "music_assistant_players", data.get("music_assistant_players", [])
        )
        if isinstance(raw_mps, str):
            raw_mps = [raw_mps]
        default_mps = [
            mp_id for mp_id in (raw_mps or []) if mp_id in valid_mp_ids
        ]
        if media_players:
            schema[vol.Optional("music_assistant_players", default=default_mps)] = (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=media_players,
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            )

        hass_apis = _get_hass_api_options(self.hass)
        valid_api_ids = {api["value"] for api in hass_apis}
        raw_apis = opts.get(CONF_LLM_HASS_API, data.get(CONF_LLM_HASS_API, []))
        if isinstance(raw_apis, str):
            raw_apis = [raw_apis]
        default_apis = [
            api_id for api_id in (raw_apis or []) if api_id in valid_api_ids
        ]
        if hass_apis:
            schema[vol.Optional(CONF_LLM_HASS_API, default=default_apis)] = (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=hass_apis,
                        multiple=True,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            )

        selected = {self.providers["sys1_provider"], self.providers["sys2_provider"]}
        if "OpenRouter" in selected:
            schema[
                vol.Required(
                    CONF_API_KEY,
                    default=opts.get(CONF_API_KEY, data.get(CONF_API_KEY, "")),
                )
            ] = selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            )
        if "Ollama" in selected:
            schema[
                vol.Required(
                    CONF_URL,
                    default=opts.get(CONF_URL, data.get(CONF_URL, DEFAULT_OLLAMA_URL)),
                )
            ] = str
        if "LM Studio" in selected:
            schema[
                vol.Required(
                    CONF_LM_STUDIO_URL,
                    default=opts.get(
                        CONF_LM_STUDIO_URL,
                        data.get(CONF_LM_STUDIO_URL, DEFAULT_LM_STUDIO_URL),
                    ),
                )
            ] = str

        return self.async_show_form(
            step_id="models",
            data_schema=vol.Schema(schema),
            errors=errors,
        )
