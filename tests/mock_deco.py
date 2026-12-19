"""End-to-end test of deco_lite.api against a mock Deco implementing the LuCI protocol."""

import asyncio
import base64
import hashlib
import json
import sys
from urllib.parse import parse_qs

import aiohttp
from aiohttp import web
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives import padding as sp
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

sys.path.insert(0, "/home/claude/deco_lite/custom_components")
from deco_lite.api import DecoApi, DecoAuthError  # noqa: E402

PASSWORD = "s3cret-pass"
pw_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
sign_key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
STATE = {"seq": 12345, "session": None, "writes": 0, "requests": [], "expire_next": False}


def rsa_dec(key, hexstr):
    size = key.key_size // 8
    raw = bytes.fromhex(hexstr)
    return b"".join(key.decrypt(raw[i:i + size], padding.PKCS1v15()) for i in range(0, len(raw), size))


def aes_enc(k, iv, data):
    p = sp.PKCS7(128).padder(); d = p.update(data) + p.finalize()
    e = Cipher(algorithms.AES(k), modes.CBC(iv)).encryptor(); return e.update(d) + e.finalize()


def aes_dec(k, iv, data):
    d = Cipher(algorithms.AES(k), modes.CBC(iv)).decryptor(); raw = d.update(data) + d.finalize()
    u = sp.PKCS7(128).unpadder(); return u.update(raw) + u.finalize()


def nums(key):
    n = key.public_key().public_numbers(); return [format(n.n, "x"), format(n.e, "x")]


def unpack(body):
    q = parse_qs(body)
    sign = rsa_dec(sign_key, q["sign"][0]).decode()
    parts = dict(p.split("=", 1) for p in sign.split("&"))
    data = q["data"][0]
    STATE["h_ok"] = parts["h"] == hashlib.md5(f"admin{PASSWORD}".encode()).hexdigest()
    assert int(parts["s"]) == STATE["seq"] + len(data), "bad seq"
    k, iv = parts["k"].encode(), parts["i"].encode()
    payload = json.loads(aes_dec(k, iv, base64.b64decode(data)))
    return payload, k, iv


def reply(k, iv, obj, **kw):
    enc = base64.b64encode(aes_enc(k, iv, json.dumps(obj).encode())).decode()
    return web.json_response({"error_code": 0, "data": enc}, **kw)


async def login(request):
    form = request.query["form"]
    body = await request.text()
    STATE["requests"].append(("login", form))
    if form == "keys":
        return web.json_response({"error_code": 0, "result": {"password": nums(pw_key)}})
    if form == "auth":
        return web.json_response({"error_code": 0, "result": {"key": nums(sign_key), "seq": STATE["seq"]}})
    payload, k, iv = unpack(body)
    assert payload["operation"] == "login"
    if rsa_dec(pw_key, payload["params"]["password"]).decode() != PASSWORD or not STATE["h_ok"]:
        return reply(k, iv, {"error_code": -5002, "result": {"attemptsAllowed": 4}})
    STATE["session"] = ("tok123", "sysauth=abcdef0123", k, iv)
    resp = reply(k, iv, {"error_code": 0, "result": {"stok": "tok123"}})
    resp.headers["Set-Cookie"] = "sysauth=abcdef0123; path=/cgi-bin/luci"
    return resp


async def admin(request):
    stok = request.match_info["stok"]; endpoint = request.match_info["ep"]; form = request.query["form"]
    STATE["requests"].append((endpoint, form))
    sess = STATE["session"]
    if not sess or stok != sess[0] or request.headers.get("Cookie") != sess[1]:
        return web.Response(status=403)
    if STATE["expire_next"]:
        STATE["expire_next"] = False; STATE["session"] = None
        return web.json_response({"error_code": -5002})
    payload, k, iv = unpack(await request.text())
    assert (k, iv) == (sess[2], sess[3]) and STATE["h_ok"]
    if payload["operation"] != "read":
        STATE["writes"] += 1
    b64 = lambda s: base64.b64encode(s.encode()).decode()
    if (endpoint, form) == ("device", "device_list"):
        res = {"device_list": [
            {"mac": "AA-BB-CC-00-00-01", "role": "master", "group_status": "connected", "inet_status": "online",
             "custom_nickname": b64("Woonkamer"), "device_model": "X50", "software_ver": "1.2", "hardware_ver": "1.0", "signal_level": {}},
            {"mac": "AA-BB-CC-00-00-02", "role": "slave", "group_status": "connected", "nickname": "living_room",
             "device_model": "X50", "signal_level": {"band2_4": "3", "band5": "2"}},
            {"mac": "AA-BB-CC-00-00-03", "role": "slave", "group_status": "disconnected", "custom_nickname": b64("study_room"),
             "signal_level": {"band2_4": 0, "band5": 0}}]}
    elif (endpoint, form) == ("client", "client_list"):
        assert payload["params"]["device_mac"] == "default"
        res = {"client_list": [
            {"mac": "11-22-33-44-55-66", "name": b64("Jasper's phone"), "ip": "192.168.68.20", "online": True, "connection_type": "band5", "down_speed": 800, "up_speed": 80},
            {"mac": "11-22-33-44-55-77", "name": b64("Gamepc"), "ip": "192.168.68.21", "online": True, "connection_type": "wired", "down_speed": 32000, "up_speed": 1600},
            {"mac": "11-22-33-44-55-88", "name": b64("Doorbell"), "ip": "192.168.68.22", "online": True, "connection_type": "band2_4"},
            {"mac": "11-22-33-44-55-99", "name": b64("Old tablet"), "ip": "192.168.68.23", "online": False, "connection_type": "band5"}]}
    elif (endpoint, form) == ("wireless", "wlan"):
        res = {"band2_4": {"host": {"enable": True, "ssid": b64("onzewifi"), "password": "x"}, "guest": {"enable": False}},
               "band5_1": {"host": {"enable": True}, "guest": {"enable": False}}}
    else:
        return web.Response(status=404)
    return reply(k, iv, {"error_code": 0, "result": res})


def make_app():
    app = web.Application()
    app.router.add_post("/cgi-bin/luci/;stok=/login", login)
    app.router.add_post("/cgi-bin/luci/;stok={stok}/admin/{ep}", admin)
    return app


async def main():
    app = web.Application()
    app.router.add_post("/cgi-bin/luci/;stok=/login", login)
    app.router.add_post("/cgi-bin/luci/;stok={stok}/admin/{ep}", admin)
    runner = web.AppRunner(app); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 8765); await site.start()

    from deco_lite.coordinator import parse_clients, parse_units, parse_wifi

    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as s:
        # wrong password
        bad = DecoApi(s, "127.0.0.1:8765", "nope")
        try:
            await bad.async_get_units(); raise SystemExit("FAIL: bad password accepted")
        except DecoAuthError as e:
            print("OK  wrong password rejected:", e)

        api = DecoApi(s, "127.0.0.1:8765", PASSWORD)
        units = parse_units(await api.async_get_units())
        clients = parse_clients(await api.async_get_clients())
        wifi = parse_wifi(await api.async_get_wlan())
        print("OK  units:", json.dumps(units, indent=1))
        print("OK  clients:", clients)
        print("OK  wifi:", wifi)
        assert units["AA:BB:CC:00:00:01"]["name"] == "Woonkamer" and units["AA:BB:CC:00:00:01"]["internet"] is True
        assert units["AA:BB:CC:00:00:02"]["name"] == "Living Room" and units["AA:BB:CC:00:00:02"]["signal_5g"] == 2
        assert units["AA:BB:CC:00:00:03"]["online"] is False
        assert len(clients) == 3 and clients["11:22:33:44:55:66"]["name"] == "Jasper's phone"
        assert wifi == {"main": True, "guest": False}
        assert "ssid" not in json.dumps(wifi)

        logins_before = sum(1 for r in STATE["requests"] if r == ("login", "login"))
        STATE["expire_next"] = True
        await api.async_get_units()
        logins_after = sum(1 for r in STATE["requests"] if r == ("login", "login"))
        assert logins_after == logins_before + 1, "should re-login once after expiry"
        print("OK  expired session -> re-login and retry worked")

        STATE["session"] = None  # simulate owner login elsewhere: next request 403
        await api.async_get_clients()
        print("OK  403 mid-session -> re-login worked")

        assert STATE["writes"] == 0, "non-read operation sent!"
        print("OK  only read operations were sent:", sorted(set(r for r in STATE["requests"])))
    await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
