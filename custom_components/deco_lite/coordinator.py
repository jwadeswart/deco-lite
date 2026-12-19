"""Polling coordinator: three read calls, change logging, nothing else."""

from __future__ import annotations

from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import DecoApi, DecoAuthError, DecoError
from .const import DOMAIN, EVENT, WIFI_NETWORKS, WIFI_REFRESH_SECONDS

_LOGGER = logging.getLogger(__name__)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "on", "true", "enable", "enabled"}


def _sections(config: Any, path: tuple[str, ...]) -> list[dict]:
    nodes = [config]
    for pattern in path:
        nodes = [
            value
            for node in nodes
            if isinstance(node, dict)
            for key, value in node.items()
            if (str(key).startswith(pattern[:-1]) if pattern.endswith("*") else str(key) == pattern)
        ]
    return [n for n in nodes if isinstance(n, dict)]


def parse_wifi(config: Any) -> dict[str, bool]:
    """Only the on/off state of each network. SSIDs and passwords are never kept."""
    states: dict[str, bool] = {}
    for key, (_label, path) in WIFI_NETWORKS.items():
        flags = [_as_bool(s["enable"]) for s in _sections(config, path) if "enable" in s]
        if flags:
            states[key] = any(flags)
    return states


def _signal(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def pretty_name(name: Any) -> str:
    """'study_room' -> 'Study Room'; names you typed yourself ('Zolder', 'Living Room') stay as they are."""
    if not isinstance(name, str) or not name.strip():
        return "Deco"
    name = name.strip()
    if " " not in name and ("_" in name or name.islower()):
        return name.replace("_", " ").title()
    return name


def parse_units(raw: list[dict]) -> dict[str, dict]:
    units = {}
    for u in raw:
        mac = (u.get("mac") or "").upper().replace("-", ":")
        if not mac:
            continue
        signal = u.get("signal_level") or {}
        inet = u.get("inet_status")
        units[mac] = {
            "name": pretty_name(u.get("custom_nickname") or u.get("nickname")),
            "model": u.get("device_model"),
            "sw_version": u.get("software_ver"),
            "hw_version": u.get("hardware_ver"),
            "master": u.get("role") == "master",
            "online": u.get("group_status") == "connected",
            "internet": (str(inet).lower() in ("online", "connected", "up")) if inet is not None else None,
            "signal_2g": _signal(signal.get("band2_4")),
            "signal_5g": _signal(signal.get("band5")),
        }
    return units


def parse_clients(raw: list[dict]) -> dict[str, dict]:
    clients = {}
    for c in raw:
        if c.get("online") is False:
            continue
        mac = (c.get("mac") or "").upper().replace("-", ":")
        if not mac:
            continue
        clients[mac] = {
            "name": c.get("name") or mac,
            "ip": c.get("ip"),
            "band": c.get("connection_type") or "unknown",
        }
    return clients


class DecoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the Deco and logs what changed."""

    def __init__(self, hass: HomeAssistant, api: DecoApi, scan_interval: int) -> None:
        super().__init__(
            hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=scan_interval)
        )
        self.api = api
        self._wifi: dict[str, bool] = {}
        self._wifi_read_at = 0.0

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            units = parse_units(await self.api.async_get_units())
            clients = parse_clients(await self.api.async_get_clients())
            if time.monotonic() - self._wifi_read_at > WIFI_REFRESH_SECONDS or not self._wifi:
                self._wifi = parse_wifi(await self.api.async_get_wlan())
                self._wifi_read_at = time.monotonic()
        except DecoAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except DecoError as err:
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # noqa: BLE001 - network errors etc.
            raise UpdateFailed(f"{type(err).__name__}: {err}") from err

        new = {"units": units, "clients": clients, "wifi": dict(self._wifi)}
        if self.data:
            self._log_changes(self.data, new)
        else:
            _LOGGER.info(
                "Deco Lite started: %d units (%d online), %d clients, wifi=%s",
                len(units), sum(u["online"] for u in units.values()), len(clients), self._wifi,
            )
        return new

    def _event(self, kind: str, **data: Any) -> None:
        self.hass.bus.async_fire(EVENT, {"type": kind, **data})

    def _log_changes(self, old: dict, new: dict) -> None:
        for mac, unit in new["units"].items():
            before = old["units"].get(mac)
            if before is None:
                _LOGGER.info("Deco unit appeared: %s", unit["name"])
                continue
            if before["online"] != unit["online"]:
                state = "online" if unit["online"] else "OFFLINE"
                _LOGGER.warning("Deco unit %s is now %s", unit["name"], state)
                self._event("unit_online" if unit["online"] else "unit_offline", name=unit["name"], mac=mac)
            if before["internet"] is not None and before["internet"] != unit["internet"]:
                _LOGGER.warning("Internet on %s is now %s", unit["name"], "up" if unit["internet"] else "DOWN")
                self._event("internet_up" if unit["internet"] else "internet_down", name=unit["name"])
        for mac in old["units"].keys() - new["units"].keys():
            _LOGGER.warning("Deco unit disappeared from the mesh: %s", old["units"][mac]["name"])

        for key, on in new["wifi"].items():
            if key in old["wifi"] and old["wifi"][key] != on:
                _LOGGER.warning("%s was turned %s", WIFI_NETWORKS[key][0], "on" if on else "off")
                self._event("wifi_changed", network=key, enabled=on)

        joined = new["clients"].keys() - old["clients"].keys()
        left = old["clients"].keys() - new["clients"].keys()
        for mac in joined:
            c = new["clients"][mac]
            _LOGGER.info("Client joined: %s (%s, %s)", c["name"], c["ip"], c["band"])
            self._event("client_joined", name=c["name"], mac=mac, band=c["band"])
        for mac in left:
            c = old["clients"][mac]
            _LOGGER.info("Client left: %s", c["name"])
            self._event("client_left", name=c["name"], mac=mac)
