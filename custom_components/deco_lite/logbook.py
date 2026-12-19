"""Show Deco Lite changes in Home Assistant's Activity page."""

from __future__ import annotations

from homeassistant.components.logbook import LOGBOOK_ENTRY_MESSAGE, LOGBOOK_ENTRY_NAME
from homeassistant.core import Event, HomeAssistant, callback

from .const import DOMAIN, EVENT


@callback
def async_describe_events(hass: HomeAssistant, async_describe_event) -> None:
    """Entries read as e.g. 'Deco  Study Room went offline'."""

    @callback
    def describe(event: Event) -> dict[str, str]:
        return {
            LOGBOOK_ENTRY_NAME: "Deco",
            LOGBOOK_ENTRY_MESSAGE: event.data.get("message") or event.data.get("type", "changed"),
        }

    async_describe_event(DOMAIN, EVENT, describe)
