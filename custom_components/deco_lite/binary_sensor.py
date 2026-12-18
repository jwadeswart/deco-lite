"""Unit online, internet and Wi-Fi network status."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import WIFI_NETWORKS
from .entity import MeshEntity, UnitEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator, _ = entry.runtime_data
    entities: list[BinarySensorEntity] = []
    for mac, unit in coordinator.data["units"].items():
        entities.append(UnitOnline(coordinator, mac))
        if unit["master"] and unit["internet"] is not None:
            entities.append(UnitInternet(coordinator, mac))
    for key in coordinator.data["wifi"]:
        entities.append(WifiNetwork(coordinator, entry.entry_id, key))
    async_add_entities(entities)


class UnitOnline(UnitEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_name = "Mesh"

    def __init__(self, coordinator, mac):
        super().__init__(coordinator, mac, "online")

    @property
    def available(self) -> bool:
        # A unit missing from the list is reported as offline, not unavailable.
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        return bool(self.unit and self.unit["online"])

    @property
    def extra_state_attributes(self):
        return {"role": "main" if self.unit and self.unit["master"] else "satellite"}


class UnitInternet(UnitEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_name = "Internet"

    def __init__(self, coordinator, mac):
        super().__init__(coordinator, mac, "internet")

    @property
    def is_on(self) -> bool | None:
        return self.unit["internet"] if self.unit else None


class WifiNetwork(MeshEntity, BinarySensorEntity):
    _attr_icon = "mdi:wifi"

    def __init__(self, coordinator, entry_id, key):
        super().__init__(coordinator, entry_id, f"wifi_{key}")
        self.key = key
        self._attr_name = WIFI_NETWORKS[key][0]

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data["wifi"].get(self.key)
