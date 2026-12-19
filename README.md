# Deco Lite

A slim, **read-only** Home Assistant integration for TP-Link Deco mesh Wi-Fi.

It reads three things and nothing else:

| What | Entities |
|---|---|
| **Units** | `binary_sensor.<unit>_mesh` (online in the mesh), `binary_sensor.<main unit>_internet` |
| **Signal** | `sensor.<unit>_backhaul_signal_2_4_ghz` / `_5_ghz`: the signal level of each satellite's wireless link back into the mesh, as the Deco reports it (diagnostic) |
| **Wi-Fi** | `binary_sensor.deco_mesh_main_wifi`, `..._guest_wifi`, `..._iot_wifi` (on/off only) |
| **Clients** | `sensor.deco_mesh_clients` (total, with a `clients` attribute listing name, IP and band), plus counts per 2.4 GHz, 5 GHz and wired |

## What it deliberately does not do

- **No writes of any kind.** Every request is a `read` (plus the login itself). There is no reboot, no settings change and no client blocking.
- **No log download, no syslog forwarding.**
- **No SSIDs or Wi-Fi passwords are stored or exposed.** From the wireless config only the `enable` flags are kept.
- **No per-unit client polling.** Clients are read in one request for the whole mesh. Polling each unit separately is what briefly disturbs the backhaul on some firmware.
- **No extra Python packages.** It only uses `aiohttp` and `cryptography`, which ship with Home Assistant.
- Its own HTTP session with no cookie jar, so the Deco session cookie is never shared with anything else.

## Logging

Changes are logged under `custom_components.deco_lite`:

- **WARNING:** a unit goes offline or comes back, internet goes down or up, or a Wi-Fi network is switched on or off.
- **INFO:** start-up summary, and clients joining or leaving.
- **DEBUG:** logins and session renewals.

The same changes are fired as `deco_lite_event` events with `type` set to `unit_offline`, `unit_online`, `internet_down`, `internet_up`, `wifi_changed`, `client_joined` or `client_left`, so you can use them in automations.

For more detail while testing:

```yaml
logger:
  logs:
    custom_components.deco_lite: debug
```

## Install

1. In HACS → ⋮ → **Custom repositories**, add this repo as type *Integration*. Or copy `custom_components/deco_lite` into your HA `config/custom_components/`.
2. Restart Home Assistant.
3. Go to Settings → Devices & services → **Add integration** → *Deco Lite*.
   - **Host:** the IP of the **main** Deco (the one connected to your modem).
   - **Password:** the **owner** account's password (the Deco API only accepts the owner, username `admin`).
4. Optionally, set the polling interval under *Configure* (default 60 s, minimum 30 s).

## Good to know

- **Why the owner account?** The Deco's local login only accepts the owner password; manager accounts only work through TP-Link's cloud in the Deco app, so an integration can't use them. The practical setup is: Deco Lite uses the owner password, and you use a **manager** account in the Deco app day to day, so the two never kick each other out.
- **Owner session:** only one owner login can be active at a time. If you open the Deco app as the owner, Deco Lite gets logged out. It logs in again on the next poll, and if the Deco keeps refusing it, HA shows a *re-authenticate* prompt. Use a separate **manager** account in the Deco app for yourself.
- **Legacy firmware:** some older firmware (e.g. certain Deco S7 versions) uses a different, legacy web login. Deco Lite shows "unsupported firmware" for those rather than guessing.
- **New units** appear after reloading the integration.

## Credits

The login and request-encryption protocol is adapted from
[dkwolf1/ha-deco](https://github.com/dkwolf1/ha-deco), originally
[amosyuen/ha-tplink-deco](https://github.com/amosyuen/ha-tplink-deco) (MIT, see `LICENSE.upstream`).
