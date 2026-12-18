"""Minimal, read-only client for the TP-Link Deco local LuCI API.

Protocol adapted from dkwolf1/ha-deco (MIT licence, originally amosyuen/ha-tplink-deco).

This client only ever sends "read" operations. It has no code path that
reboots, writes settings, downloads logs or forwards syslog.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import math
import re
import secrets
from typing import Any
from urllib.parse import quote_plus

import aiohttp
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_LOGGER = logging.getLogger(__name__)

# TP-Link wants the AES key and IV as 16-digit decimal numbers (no leading zero).
_AES_MIN = 10**15
_AES_MAX = 10**16 - 1
_PKCS1_OVERHEAD = 11
_SESSION_EXPIRED = -5002
_COOKIE_RE = re.compile(r"(sysauth=[a-f0-9]+)")


class DecoError(Exception):
    """Base error."""


class DecoAuthError(DecoError):
    """Wrong password, or the owner account is logged in elsewhere."""


class DecoUnsupportedFirmware(DecoError):
    """Firmware uses the legacy encrypted web session (e.g. some Deco S7)."""


class _SessionExpired(DecoError):
    """Internal: session needs a fresh login."""


# ---------------------------------------------------------------- crypto


def _rsa_encrypt(n: int, e: int, plaintext: bytes) -> str:
    """RSA PKCS#1 v1.5, split into blocks and hex-concatenated (TP-Link style)."""
    key = rsa.RSAPublicNumbers(e, n).public_key()
    block = (int(math.log2(n)) + 8) >> 3
    step = block - _PKCS1_OVERHEAD
    out = []
    for i in range(0, len(plaintext), step):
        out.append(key.encrypt(plaintext[i : i + step], asym_padding.PKCS1v15()).hex())
    return "".join(out)


def _aes_encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    padder = sym_padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return enc.update(padded) + enc.finalize()


def _aes_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    raw = dec.update(data) + dec.finalize()
    unpadder = sym_padding.PKCS7(128).unpadder()
    return unpadder.update(raw) + unpadder.finalize()


def decode_name(name: Any) -> Any:
    """Deco returns client/unit names base64-encoded; fall back to the raw value."""
    if not isinstance(name, str) or not name:
        return name
    try:
        return base64.b64decode(name, validate=True).decode("utf-8")
    except Exception:  # noqa: BLE001 - not base64, keep as-is
        return name


# ---------------------------------------------------------------- client


class DecoApi:
    """Read-only Deco API client. Username is always 'admin' (the owner account)."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        password: str,
        timeout: int = 20,
    ) -> None:
        host = host.strip().rstrip("/")
        if not host.startswith(("http://", "https://")):
            host = f"http://{host}"
        self._host = host
        self._username = "admin"
        self._password = password
        self._session = session
        self._timeout = timeout
        self._lock = asyncio.Lock()
        self._reset_keys()

    @property
    def host(self) -> str:
        return self._host

    def _reset_keys(self) -> None:
        self._aes_key = str(secrets.randbelow(_AES_MAX - _AES_MIN) + _AES_MIN)
        self._aes_iv = str(secrets.randbelow(_AES_MAX - _AES_MIN) + _AES_MIN)
        self._pw_n = self._pw_e = None
        self._sign_n = self._sign_e = None
        self._seq: int | None = None
        self._stok: str | None = None
        self._cookie: str | None = None

    # ---- public read calls ---------------------------------------------

    async def async_get_units(self) -> list[dict[str, Any]]:
        """The Deco units in the mesh (online status, role, signal levels)."""
        data = await self._read("device", "device_list", {"operation": "read"})
        units = data.get("result", {}).get("device_list", [])
        for unit in units:
            for key in ("custom_nickname", "nickname"):
                if unit.get(key):
                    unit[key] = decode_name(unit[key])
        return units

    async def async_get_clients(self) -> list[dict[str, Any]]:
        """Connected clients for the whole mesh (one request, not one per unit)."""
        data = await self._read(
            "client",
            "client_list",
            {"operation": "read", "params": {"device_mac": "default"}},
        )
        clients = data.get("result", {}).get("client_list", [])
        for client in clients:
            client["name"] = decode_name(client.get("name"))
        return clients

    async def async_get_wlan(self) -> dict[str, Any]:
        """Wireless configuration; only 'enable' flags are used by this integration."""
        data = await self._read("wireless", "wlan", {"operation": "read"})
        return data.get("result", {})

    async def async_close(self) -> None:
        """Forget the session locally. No logout call, to keep the client read-only."""
        self._reset_keys()

    # ---- request plumbing ----------------------------------------------

    async def _read(self, endpoint: str, form: str, payload: dict) -> dict:
        async with self._lock:
            for attempt in (1, 2):
                if self._stok is None or self._cookie is None:
                    await self._login()
                try:
                    return await self._authed_post(endpoint, form, payload)
                except _SessionExpired:
                    if attempt == 2:
                        raise DecoError(f"{endpoint}/{form}: session keeps expiring")
                    _LOGGER.debug("Session expired during %s/%s, logging in again", endpoint, form)
                    self._reset_keys()
        raise DecoError("unreachable")

    async def _login(self) -> None:
        _LOGGER.debug("Logging in to %s", self._host)
        login_url = f"{self._host}/cgi-bin/luci/;stok=/login"

        try:
            keys = await self._post_json(login_url, {"form": "keys"}, json.dumps({"operation": "read"}))
        except aiohttp.ClientResponseError as err:
            if err.status == 401:
                raise DecoUnsupportedFirmware(
                    "This Deco uses the legacy encrypted web login, which deco_lite does not support"
                ) from None
            raise
        pw = keys["result"]["password"]
        self._pw_n, self._pw_e = int(pw[0], 16), int(pw[1], 16)

        auth = await self._post_json(login_url, {"form": "auth"}, json.dumps({"operation": "read"}))
        key = auth["result"]["key"]
        self._sign_n, self._sign_e = int(key[0], 16), int(key[1], 16)
        self._seq = int(auth["result"]["seq"])

        payload = {
            "operation": "login",
            "params": {"password": _rsa_encrypt(self._pw_n, self._pw_e, self._password.encode())},
        }
        try:
            resp = await self._post_json(login_url, {"form": "login"}, self._encode(payload))
        except aiohttp.ClientResponseError as err:
            if err.status == 403:
                raise DecoAuthError(
                    "Login refused (403): the owner account is probably logged in on another device"
                ) from None
            raise
        data = self._decrypt(resp.get("data", ""))
        if data.get("error_code") not in (0, None):
            self._reset_keys()
            attempts = (data.get("result") or {}).get("attemptsAllowed", "?")
            raise DecoAuthError(f"Login rejected (attempts left: {attempts})")
        self._stok = data["result"]["stok"]
        if self._cookie is None:
            raise DecoError("Login response had no session cookie")
        _LOGGER.debug("Logged in to Deco at %s", self._host)

    async def _authed_post(self, endpoint: str, form: str, payload: dict) -> dict:
        url = f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/{endpoint}"
        try:
            resp = await self._post_json(url, {"form": form}, self._encode(payload))
        except aiohttp.ClientResponseError as err:
            if err.status in (401, 403):
                raise _SessionExpired from None
            raise
        if resp.get("error_code") == _SESSION_EXPIRED or resp.get("data", None) == "":
            raise _SessionExpired
        data = self._decrypt(resp["data"]) if isinstance(resp.get("data"), str) else resp
        code = data.get("error_code") or data.get("errorcode")
        if code == _SESSION_EXPIRED or code == "timeout":
            raise _SessionExpired
        if code:
            raise DecoError(f"{endpoint}/{form} returned error_code={code}")
        return data

    async def _post_json(self, url: str, params: dict, body: str) -> dict:
        headers = {"Content-Type": "application/json"}
        if self._cookie:
            headers["Cookie"] = self._cookie
        try:
            async with asyncio.timeout(self._timeout):
                async with self._session.post(
                    url, params=params, data=body, headers=headers, ssl=False
                ) as resp:
                    if resp.status in (401, 403):
                        self._stok = None
                        self._cookie = None
                    resp.raise_for_status()
                    # Some firmwares redirect http -> https; stick to https from then on.
                    if resp.history and resp.url.scheme == "https" and self._host.startswith("http://"):
                        self._host = "https://" + self._host[len("http://") :]
                        _LOGGER.info("Deco redirected to HTTPS, using %s from now on", self._host)
                    for header in resp.headers.getall("Set-Cookie", []):
                        if match := _COOKIE_RE.search(header):
                            self._cookie = match.group(1)
                            break
                    result = await resp.json(content_type=None)
        except asyncio.TimeoutError as err:
            raise DecoError(f"Timeout talking to {self._host}") from err
        if not isinstance(result, dict):
            raise DecoError("Unexpected response from Deco")
        if result.get("error_code") == _SESSION_EXPIRED and self._stok:
            raise _SessionExpired
        return result

    def _encode(self, payload: dict) -> str:
        if self._seq is None or self._sign_n is None:
            raise _SessionExpired
        data = base64.b64encode(
            _aes_encrypt(self._aes_key.encode(), self._aes_iv.encode(), json.dumps(payload, separators=(",", ":")).encode())
        ).decode()
        auth_hash = hashlib.md5(f"{self._username}{self._password}".encode()).hexdigest()
        sign_text = f"k={self._aes_key}&i={self._aes_iv}&h={auth_hash}&s={self._seq + len(data)}"
        sign = _rsa_encrypt(self._sign_n, self._sign_e, sign_text.encode())
        return f"sign={sign}&data={quote_plus(data)}"

    def _decrypt(self, data: str) -> dict:
        if not data:
            raise _SessionExpired
        raw = _aes_decrypt(self._aes_key.encode(), self._aes_iv.encode(), base64.b64decode(data))
        return json.loads(raw.decode())
