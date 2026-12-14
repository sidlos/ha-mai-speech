"""Config flow for MAI Speech."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .api import (
    MaiSpeechAuthError,
    MaiSpeechClient,
    MaiSpeechConnectionError,
    MaiSpeechError,
    MaiSpeechNotFoundError,
    MaiSpeechQuotaError,
    MaiSpeechRateLimitError,
    normalize_endpoint,
)
from .const import (
    CONF_ENDPOINT,
    CONF_RATE,
    CONF_REGION,
    CONF_STT_MODEL,
    CONF_STYLE,
    CONF_TTS_MODEL,
    CONF_VOICE,
    DEFAULT_RATE,
    DEFAULT_REGION,
    DEFAULT_STT_MODEL,
    DEFAULT_STYLE,
    DEFAULT_TITLE,
    DEFAULT_TTS_LANGUAGE,
    DEFAULT_TTS_MODEL,
    DEFAULT_VOICE,
    DOMAIN,
    STT_MODELS,
    TTS_MODELS,
    TTS_STYLES,
    TTS_VOICES,
)

_LOGGER = logging.getLogger(__name__)

ENDPOINT_EXAMPLE = "https://<resource>.cognitiveservices.azure.com"

PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): PASSWORD,
        vol.Required(CONF_REGION, default=DEFAULT_REGION): TextSelector(),
        vol.Required(CONF_ENDPOINT): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
    }
)

REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_API_KEY): PASSWORD})


async def validate_input(
    hass: HomeAssistant, data: Mapping[str, Any]
) -> tuple[str | None, dict[str, str]]:
    """Check that the key, both hosts and both MAI models really work.

    1. voices/list on the regional TTS host and on the endpoint (key, region,
       endpoint).
    2. A round trip: synthesize "Test spojení." with MAI-Voice and transcribe
       it with MAI-Transcribe (models available on this resource).

    Returns (error key, placeholders); the key is None when everything works.
    """
    try:
        client = MaiSpeechClient(
            async_get_clientsession(hass),
            data[CONF_API_KEY],
            data[CONF_REGION],
            data[CONF_ENDPOINT],
        )
    except ValueError:
        return "invalid_endpoint", {}
    try:
        await client.validate()
        result = await client.self_test(
            f"{DEFAULT_VOICE}:{DEFAULT_TTS_MODEL}",
            language=DEFAULT_TTS_LANGUAGE,
            locale="cs",
            stt_model=DEFAULT_STT_MODEL,
        )
    except MaiSpeechAuthError:
        return "invalid_auth", {}
    except MaiSpeechQuotaError as err:
        return "quota_exceeded", {"error": err.message}
    except MaiSpeechRateLimitError:
        return "rate_limited", {}
    except MaiSpeechNotFoundError:
        return "invalid_endpoint", {}
    except MaiSpeechConnectionError:
        return "cannot_connect", {}
    except MaiSpeechError as err:
        _LOGGER.error("Azure Speech test failed (%s): %s", err.stage or "setup", err.message)
        if err.stage in ("tts", "stt"):
            return f"{err.stage}_test_failed", {"error": err.message}
        return "unknown", {}
    except Exception:
        _LOGGER.exception("Unexpected error while validating Azure Speech")
        return "unknown", {}
    _LOGGER.info(
        "Azure Speech test passed: TTS %s ms, STT %s ms, heard %r",
        result.tts_ms,
        result.stt_ms,
        result.heard,
    )
    return None, {}


class MaiSpeechConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for MAI Speech."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the key, region and endpoint."""
        errors: dict[str, str] = {}
        placeholders = {"endpoint_example": ENDPOINT_EXAMPLE, "error": ""}
        if user_input is not None:
            data = {
                CONF_API_KEY: user_input[CONF_API_KEY].strip(),
                CONF_REGION: user_input[CONF_REGION].strip().lower(),
                CONF_ENDPOINT: user_input[CONF_ENDPOINT].strip(),
            }
            try:
                data[CONF_ENDPOINT] = normalize_endpoint(data[CONF_ENDPOINT])
            except ValueError:
                errors[CONF_ENDPOINT] = "invalid_endpoint"
            else:
                await self.async_set_unique_id(data[CONF_ENDPOINT].removeprefix("https://"))
                self._abort_if_unique_id_configured()
                error, extra = await validate_input(self.hass, data)
                if error:
                    errors["base"] = error
                    placeholders.update(extra)
                else:
                    return self.async_create_entry(title=DEFAULT_TITLE, data=data)

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA,
                {k: v for k, v in (user_input or {}).items() if k != CONF_API_KEY},
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauth after Azure rejected the key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new (or re-enabled) key."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        placeholders = {"endpoint": entry.data[CONF_ENDPOINT], "error": ""}
        if user_input is not None:
            key = user_input[CONF_API_KEY].strip()
            error, extra = await validate_input(self.hass, {**entry.data, CONF_API_KEY: key})
            if error:
                errors["base"] = error
                placeholders.update(extra)
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_API_KEY: key})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders=placeholders,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> MaiSpeechOptionsFlow:
        """Return the options flow."""
        return MaiSpeechOptionsFlow()


class MaiSpeechOptionsFlow(OptionsFlowWithReload):
    """Models, voice, style and rate."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            user_input[CONF_VOICE] = user_input[CONF_VOICE].strip()
            user_input[CONF_RATE] = int(user_input.get(CONF_RATE, DEFAULT_RATE))
            return self.async_create_entry(data=user_input)

        voice_options = list(TTS_VOICES)
        runtime = getattr(self.config_entry, "runtime_data", None)
        if runtime is not None:
            for voice in runtime.voices_for(DEFAULT_TTS_LANGUAGE):
                base = voice.name.partition(":")[0]
                if base not in voice_options:
                    voice_options.append(base)

        schema = vol.Schema(
            {
                vol.Required(CONF_STT_MODEL, default=DEFAULT_STT_MODEL): SelectSelector(
                    SelectSelectorConfig(options=STT_MODELS, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required(CONF_VOICE, default=DEFAULT_VOICE): SelectSelector(
                    SelectSelectorConfig(
                        options=voice_options,
                        custom_value=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_TTS_MODEL, default=DEFAULT_TTS_MODEL): SelectSelector(
                    SelectSelectorConfig(options=TTS_MODELS, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required(CONF_STYLE, default=DEFAULT_STYLE): SelectSelector(
                    SelectSelectorConfig(
                        options=TTS_STYLES,
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key=CONF_STYLE,
                    )
                ),
                vol.Required(CONF_RATE, default=DEFAULT_RATE): NumberSelector(
                    NumberSelectorConfig(
                        min=-50,
                        max=100,
                        step=5,
                        unit_of_measurement="%",
                        mode=NumberSelectorMode.SLIDER,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, self.config_entry.options),
        )
