"""Set up deco_lite in a real Home Assistant test instance against the mock Deco."""

import logging

from aiohttp import web
import pytest
from homeassistant.core import HomeAssistant
from homeassistant import config_entries

from tests import mock_deco


@pytest.fixture
async def deco_server(socket_enabled):
    runner = web.AppRunner(mock_deco.make_app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 8766)
    await site.start()
    yield "127.0.0.1:8766"
    await runner.cleanup()


async def test_full_flow(hass: HomeAssistant, deco_server, caplog) -> None:
    caplog.set_level(logging.INFO, logger="custom_components.deco_lite")

    result = await hass.config_entries.flow.async_init("deco_lite", context={"source": config_entries.SOURCE_USER})
    assert result["type"] == "form"
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": deco_server, "password": "wrong"})
    assert bad["errors"] == {"base": "invalid_auth"}
    ok = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": deco_server, "password": mock_deco.PASSWORD})
    assert ok["type"] == "create_entry", ok
    await hass.async_block_till_done()

    states = {s.entity_id: s for s in hass.states.async_all()}
    for eid, s in sorted(states.items()):
        print(eid, "=", s.state, dict(s.attributes) if "clients" == eid.split(".")[1].split("_")[-1] else "")

    def find(suffix):
        hits = [e for e in states if e.endswith(suffix)]
        assert hits, f"no entity ending {suffix}: {list(states)}"
        return states[hits[0]]

    assert find("deco_mesh_clients").state == "3"
    assert find("clients_2_4_ghz").state == "1"
    assert find("clients_5_ghz").state == "1"
    assert find("clients_wired").state == "1"
    assert find("main_wifi").state == "on"
    assert find("guest_wifi").state == "off"
    assert find("woonkamer_internet").state == "on"
    assert find("study_room_mesh").state == "off"
    assert find("living_room_backhaul_signal_5_ghz").state == "2"
    names = [c["name"] for c in find("deco_mesh_clients").attributes["clients"]]
    assert names == ["Doorbell", "Gamepc", "Jasper's phone"]

    # Change: a unit goes offline, a client leaves -> warning log + events
    events = []
    hass.bus.async_listen("deco_lite_event", lambda e: events.append(e.data))
    entry = hass.config_entries.async_entries("deco_lite")[0]
    coordinator, _ = entry.runtime_data
    orig = coordinator.api.async_get_units

    async def units_with_offline():
        units = await orig()
        units[1]["group_status"] = "disconnected"
        return units

    coordinator.api.async_get_units = units_with_offline
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert any("is now OFFLINE" in r.message for r in caplog.records), caplog.text
    assert {"type": "unit_offline", "name": "Living Room", "mac": "AA:BB:CC:00:00:02"} in events
    assert hass.states.get(find("living_room_mesh").entity_id).state == "off"
    print("LOG:", [r.getMessage() for r in caplog.records if "deco_lite" in r.name])

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert mock_deco.STATE["writes"] == 0


def test_pretty_name():
    from custom_components.deco_lite.coordinator import pretty_name
    assert pretty_name("study_room") == "Study Room"
    assert pretty_name("bedroom") == "Bedroom"
    assert pretty_name("Living Room") == "Living Room"
    assert pretty_name("Zolder") == "Zolder"
    assert pretty_name("TV_hoek") == "Tv Hoek"
    assert pretty_name(None) == "Deco"
