"""Backhaul signal per unit, and client counts for the mesh."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfDataRate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import BANDS
from .entity import MeshEntity, UnitEntity

CLIENT_GROUPS = {
    "clients": ("Clients", None, "mdi:devices"),
    "clients_2g": ("Clients 2.4 GHz", ("band2_4",), "mdi:wifi"),
    "clients_5g": ("Clients 5 GHz", ("band5", "band5_1", "band5_2", "band6"), "mdi:wifi"),
    "clients_wired": ("Clients wired", ("wired",), "mdi:ethernet"),
}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator, _ = entry.runtime_data
    entities: list[SensorEntity] = [
        ClientCount(coordinator, entry.entry_id, key) for key in CLIENT_GROUPS
    ]
    entities += [MeshTraffic(coordinator, entry.entry_id, d) for d in ("down", "up")]
    for mac, unit in coordinator.data["units"].items():
        # The main unit has no wireless backhaul, so it usually reports no signal.
        for band in ("2g", "5g"):
            if unit[f"signal_{band}"] is not None:
                entities.append(UnitSignal(coordinator, mac, band))
    async_add_entities(entities)


class UnitSignal(UnitEntity, SensorEntity):
    """Signal level of the unit's wireless link back into the mesh (as reported by the Deco)."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:wifi-strength-2"

    def __init__(self, coordinator, mac, band):
        super().__init__(coordinator, mac, f"signal_{band}")
        self.band = band
        self._attr_name = f"Backhaul signal {'2.4' if band == '2g' else '5'} GHz"

    @property
    def native_value(self) -> int | None:
        return self.unit[f"signal_{self.band}"] if self.unit else None


class ClientCount(MeshEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "clients"

    def __init__(self, coordinator, entry_id, key):
        super().__init__(coordinator, entry_id, key)
        self.key = key
        self._attr_name, self._bands, self._attr_icon = CLIENT_GROUPS[key]

    def _matching(self) -> dict[str, dict]:
        clients = self.coordinator.data["clients"]
        if self._bands is None:
            return clients
        return {m: c for m, c in clients.items() if c["band"] in self._bands}

    @property
    def native_value(self) -> int:
        return len(self._matching())

    @property
    def extra_state_attributes(self):
        if self.key != "clients":
            return None
        # Name, IP and band per client; sorted so the list is easy to read in HA.
        return {
            "clients": [
                {
                    "name": c["name"],
                    "ip": c["ip"],
                    "band": BANDS.get(c["band"], c["band"]),
                    "down_kB_s": c["down_kbps"],
                    "up_kB_s": c["up_kbps"],
                }
                for c in sorted(self._matching().values(), key=lambda c: str(c["name"]).lower())
            ]
        }


class MeshTraffic(MeshEntity, SensorEntity):
    """Total current download/upload of all clients, with the busiest devices as attributes."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_device_class = SensorDeviceClass.DATA_RATE
    _attr_native_unit_of_measurement = UnitOfDataRate.KILOBYTES_PER_SECOND
    _attr_suggested_unit_of_measurement = UnitOfDataRate.MEGABITS_PER_SECOND

    def __init__(self, coordinator, entry_id, direction):
        super().__init__(coordinator, entry_id, f"traffic_{direction}")
        self.direction = direction
        self._attr_name = "Download" if direction == "down" else "Upload"
        self._attr_icon = "mdi:download-network" if direction == "down" else "mdi:upload-network"

    @property
    def native_value(self) -> float:
        key = f"{self.direction}_kbps"
        return round(sum(c[key] for c in self.coordinator.data["clients"].values()), 1)

    @property
    def extra_state_attributes(self):
        key = f"{self.direction}_kbps"
        busiest = sorted(self.coordinator.data["clients"].values(), key=lambda c: c[key], reverse=True)[:5]
        return {"top_devices": [{"name": c["name"], "kB_s": c[key]} for c in busiest if c[key] > 0]}
