"""Config flow: host + owner password, optional polling interval."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import callback

from .api import DecoApi, DecoAuthError, DecoUnsupportedFirmware
from .const import (
    CONF_SCAN_INTERVAL,
    CONF_WEAK_SIGNAL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_WEAK_SIGNAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)
from .coordinator import parse_units


async def _validate(hass, host: str, password: str) -> tuple[str, str]:
    from . import make_session

    session = make_session(hass)
    try:
        api = DecoApi(session, host, password)
        units = parse_units(await api.async_get_units())
    finally:
        await session.close()
    master = next((mac for mac, u in units.items() if u["master"]), None) or next(iter(units), host)
    return master, api.host


class DecoLiteConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                unique_id, host = await _validate(
                    self.hass, user_input[CONF_HOST], user_input[CONF_PASSWORD]
                )
            except DecoAuthError:
                errors["base"] = "invalid_auth"
            except DecoUnsupportedFirmware:
                errors["base"] = "unsupported_firmware"
            except Exception:  # noqa: BLE001
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="Deco",
                    data={CONF_HOST: host, CONF_PASSWORD: user_input[CONF_PASSWORD]},
                )

        schema = vol.Schema(
            {vol.Required(CONF_HOST, default="192.168.68.1"): str, vol.Required(CONF_PASSWORD): str}
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            try:
                await _validate(self.hass, entry.data[CONF_HOST], user_input[CONF_PASSWORD])
            except DecoAuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return DecoLiteOptionsFlow()


class DecoLiteOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL, default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=3600)),
                vol.Required(
                    CONF_WEAK_SIGNAL, default=opts.get(CONF_WEAK_SIGNAL, DEFAULT_WEAK_SIGNAL)
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
