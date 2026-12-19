"""Polling coordinator: three read calls, change logging, nothing else."""

from __future__ import annotations

from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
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


def _rate(value: Any) -> float:
    try:
        return round(float(value) / 8, 1)
    except (TypeError, ValueError):
        return 0.0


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
            # Same conversion as the upstream integration: raw value / 8 = kB/s.
            "down_kbps": _rate(c.get("down_speed")),
            "up_kbps": _rate(c.get("up_speed")),
        }
    return clients


BAND_LABEL = {"band2_4": "2.4 GHz", "band5": "5 GHz", "band5_1": "5 GHz", "band5_2": "5 GHz (2)", "band6": "6 GHz", "wired": "wired"}


def _band(band: str) -> str:
    return BAND_LABEL.get(band, band)


def _duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 1:
        return "under a minute"
    if minutes < 90:
        return f"{minutes} min"
    return f"{minutes / 60:.1f} h"


class DecoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the Deco and records what changed (log file + Activity)."""

    def __init__(
        self, hass: HomeAssistant, api: DecoApi, scan_interval: int, entry_id: str, weak_signal: int
    ) -> None:
        super().__init__(
            hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=scan_interval)
        )
        self.api = api
        self.weak_signal = weak_signal
        self._wifi: dict[str, bool] = {}
        self._wifi_read_at = 0.0
        self._offline_since: dict[str, float] = {}
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry_id}.known_clients")
        self._known: dict[str, str] = {}  # mac -> name of every device ever seen
        self._known_loaded = False

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self._known = stored.get("known", {})
            self._known_loaded = True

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
        self._remember_clients(clients)
        return new

    # ---- known devices ---------------------------------------------------

    def _remember_clients(self, clients: dict[str, dict]) -> None:
        first_run = not self._known_loaded
        changed = False
        for mac, c in clients.items():
            if mac not in self._known:
                if not first_run:
                    self._record(
                        "new_device", logging.WARNING,
                        f"New device on the network: {c['name']} ({c['ip']}, {_band(c['band'])})",
                        name=c["name"], mac=mac, ip=c["ip"],
                    )
                self._known[mac] = c["name"]
                changed = True
            elif self._known[mac] != c["name"]:
                self._known[mac] = c["name"]
                changed = True
        if first_run:
            # Everything present at the very first start counts as already known.
            self._known_loaded = True
            _LOGGER.info("Remembered %d existing devices; only new ones will be reported", len(self._known))
        if changed:
            self._store.async_delay_save(lambda: {"known": self._known}, 10)

    # ---- activity --------------------------------------------------------

    def _record(self, kind: str, level: int, message: str, **data: Any) -> None:
        """One change: a line in the HA log and an entry in the Activity page."""
        _LOGGER.log(level, message)
        self.hass.bus.async_fire(EVENT, {"type": kind, "message": message, **data})

    def _log_changes(self, old: dict, new: dict) -> None:
        now = time.monotonic()
        for mac, unit in new["units"].items():
            name = unit["name"]
            before = old["units"].get(mac)
            if before is None:
                self._record("unit_added", logging.INFO, f"{name} joined the mesh", name=name, mac=mac)
                continue

            if before["online"] and not unit["online"]:
                self._offline_since[mac] = now
                self._record("unit_offline", logging.WARNING, f"{name} went offline", name=name, mac=mac)
            elif not before["online"] and unit["online"]:
                since = self._offline_since.pop(mac, None)
                gone = f" after {_duration(now - since)}" if since else ""
                hint = " (likely a reboot)" if since and now - since < 600 else ""
                self._record(
                    "unit_online", logging.WARNING, f"{name} is back online{gone}{hint}",
                    name=name, mac=mac, offline_seconds=round(now - since) if since else None,
                )

            if before["internet"] is not None and unit["internet"] is not None and before["internet"] != unit["internet"]:
                self._record(
                    "internet_up" if unit["internet"] else "internet_down", logging.WARNING,
                    f"Internet is {'back up' if unit['internet'] else 'DOWN'} (reported by {name})", name=name,
                )

            for band, label in (("signal_2g", "2.4 GHz"), ("signal_5g", "5 GHz")):
                was, cur = before[band], unit[band]
                if was is None or cur is None or not unit["online"]:
                    continue
                if was > self.weak_signal >= cur:
                    self._record(
                        "weak_signal", logging.WARNING,
                        f"{name}: {label} backhaul signal dropped to {cur}", name=name, band=label, signal_level=cur,
                    )
                elif was <= self.weak_signal < cur:
                    self._record(
                        "signal_recovered", logging.INFO,
                        f"{name}: {label} backhaul signal recovered to {cur}", name=name, band=label, signal_level=cur,
                    )

        for mac in old["units"].keys() - new["units"].keys():
            name = old["units"][mac]["name"]
            self._record("unit_removed", logging.WARNING, f"{name} disappeared from the mesh", name=name, mac=mac)

        for key, on in new["wifi"].items():
            if key in old["wifi"] and old["wifi"][key] != on:
                label = WIFI_NETWORKS[key][0]
                self._record(
                    "wifi_changed", logging.WARNING, f"{label} was turned {'on' if on else 'off'}",
                    network=key, enabled=on,
                )

        old_c, new_c = old["clients"], new["clients"]
        for mac in new_c.keys() - old_c.keys():
            c = new_c[mac]
            if mac in self._known:  # brand-new devices get their own 'new_device' entry
                self._record(
                    "client_joined", logging.INFO, f"{c['name']} connected ({_band(c['band'])})",
                    name=c["name"], mac=mac, band=c["band"],
                )
        for mac in old_c.keys() - new_c.keys():
            c = old_c[mac]
            self._record("client_left", logging.INFO, f"{c['name']} disconnected", name=c["name"], mac=mac)
        for mac in new_c.keys() & old_c.keys():
            was, cur = old_c[mac]["band"], new_c[mac]["band"]
            if was != cur and "unknown" not in (was, cur):
                c = new_c[mac]
                self._record(
                    "band_changed", logging.INFO, f"{c['name']} switched from {_band(was)} to {_band(cur)}",
                    name=c["name"], mac=mac, old_band=was, new_band=cur,
                )
