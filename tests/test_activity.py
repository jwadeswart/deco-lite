"""Change detection -> log lines, events and Activity (logbook) entries."""

import copy
import logging

from aiohttp import web
import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant

from tests import mock_deco


@pytest.fixture
async def deco_server(socket_enabled):
    runner = web.AppRunner(mock_deco.make_app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 8767).start()
    yield "127.0.0.1:8767"
    await runner.cleanup()


async def test_activity(hass: HomeAssistant, deco_server, caplog) -> None:
    caplog.set_level(logging.INFO, logger="custom_components.deco_lite")
    flow = await hass.config_entries.flow.async_init("deco_lite", context={"source": config_entries.SOURCE_USER})
    await hass.config_entries.flow.async_configure(flow["flow_id"], {"host": deco_server, "password": mock_deco.PASSWORD})
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries("deco_lite")[0]
    coord, _ = entry.runtime_data

    events = []
    hass.bus.async_listen("deco_lite_event", lambda e: events.append(e.data))

    # traffic sensors from the first poll: (800 + 32000) / 8 = 4100 kB/s
    down = hass.states.get("sensor.deco_mesh_download")
    print("download:", down.state, down.attributes.get("unit_of_measurement"), down.attributes.get("top_devices"))
    assert down.attributes["top_devices"][0]["name"] == "Gamepc"

    base_units = await coord.api.async_get_units()
    base_clients = await coord.api.async_get_clients()

    async def poll(units, clients):
        async def u(): return copy.deepcopy(units)
        async def c(): return copy.deepcopy(clients)
        coord.api.async_get_units, coord.api.async_get_clients = u, c
        await coord.async_refresh()
        await hass.async_block_till_done()

    # 1) living room goes offline, its 5 GHz signal is weak, phone hops to 2.4, a new device appears
    units = copy.deepcopy(base_units); clients = copy.deepcopy(base_clients)
    units[1]["signal_level"] = {"band2_4": "3", "band5": "1"}
    clients[0]["connection_type"] = "band2_4"
    clients.append({"mac": "DE-AD-BE-EF-00-01", "name": "Unknown-ESP", "ip": "192.168.68.99", "online": True, "connection_type": "band2_4"})
    await poll(units, clients)
    units2 = copy.deepcopy(units); units2[1]["group_status"] = "disconnected"
    clients2 = [c for c in clients if c["mac"] != "11-22-33-44-55-88"]  # doorbell leaves
    await poll(units2, clients2)
    await poll(units, clients2)  # back online
    # 2) known device returns -> 'connected', not 'new'
    await poll(units, clients)

    for e in events:
        print(" -", e["type"], "|", e["message"])
    types = [e["type"] for e in events]
    assert "new_device" in types and "Unknown-ESP" in next(e["message"] for e in events if e["type"] == "new_device")
    assert types.count("new_device") == 1, "existing devices must not be reported as new"
    assert "band_changed" in types
    assert "weak_signal" in types
    assert "unit_offline" in types and "unit_online" in types
    back = next(e["message"] for e in events if e["type"] == "unit_online")
    assert "after" in back and "likely a reboot" in back
    assert "client_left" in types
    assert any(e["type"] == "client_joined" and e["name"] == "Doorbell" for e in events)

    # Activity page: the logbook description our integration registers
    from custom_components.deco_lite import logbook as deco_logbook
    from homeassistant.core import Event
    registered = {}
    deco_logbook.async_describe_events(hass, lambda domain, ev, fn: registered.setdefault(ev, fn))
    for e in events[:3]:
        print("activity entry:", registered["deco_lite_event"](Event("deco_lite_event", e)))
    first = registered["deco_lite_event"](Event("deco_lite_event", events[0]))
    assert first == {"name": "Deco", "message": events[0]["message"]}

    assert mock_deco.STATE["writes"] == 0
    await hass.config_entries.async_unload(entry.entry_id)
