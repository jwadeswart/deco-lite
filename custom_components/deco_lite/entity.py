"""Shared entity bases."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DecoCoordinator


class MeshEntity(CoordinatorEntity[DecoCoordinator]):
    """Entity on the virtual 'Deco mesh' device (Wi-Fi + clients)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DecoCoordinator, entry_id: str, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Deco mesh",
            manufacturer="TP-Link",
            model="Deco mesh",
        )


class UnitEntity(CoordinatorEntity[DecoCoordinator]):
    """Entity on one physical Deco unit."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DecoCoordinator, mac: str, key: str) -> None:
        super().__init__(coordinator)
        self.mac = mac
        unit = coordinator.data["units"][mac]
        self._attr_unique_id = f"{mac}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac)},
            connections={(CONNECTION_NETWORK_MAC, mac.lower())},
            name=unit["name"],
            manufacturer="TP-Link",
            model=unit["model"],
            sw_version=unit["sw_version"],
            hw_version=unit["hw_version"],
        )

    @property
    def unit(self) -> dict | None:
        return self.coordinator.data["units"].get(self.mac)

    @property
    def available(self) -> bool:
        return super().available and self.unit is not None
