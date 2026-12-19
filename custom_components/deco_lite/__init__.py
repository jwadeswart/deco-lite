"""Deco Lite: a slim, read-only TP-Link Deco integration."""

from __future__ import annotations

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant

from .api import DecoApi
from .const import CONF_SCAN_INTERVAL, CONF_WEAK_SIGNAL, DEFAULT_SCAN_INTERVAL, DEFAULT_WEAK_SIGNAL
from .coordinator import DecoCoordinator

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


def make_session(hass: HomeAssistant) -> aiohttp.ClientSession:
    # A private session that this integration owns and closes itself: no cookie
    # jar (the Deco session cookie is sent by hand and never shared), and no
    # certificate check because Decos use self-signed certificates.
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(ssl=False, limit=2),
        cookie_jar=aiohttp.DummyCookieJar(),
        headers={"User-Agent": "HomeAssistant deco_lite"},
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = make_session(hass)
    api = DecoApi(session, entry.data[CONF_HOST], entry.data[CONF_PASSWORD])
    interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    weak = entry.options.get(CONF_WEAK_SIGNAL, DEFAULT_WEAK_SIGNAL)
    coordinator = DecoCoordinator(hass, api, interval, entry.entry_id, weak)
    try:
        await coordinator.async_load()
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await session.close()
        raise

    entry.runtime_data = (coordinator, session)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        coordinator, session = entry.runtime_data
        await coordinator.api.async_close()
        await session.close()
    return ok
