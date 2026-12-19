# Deco Lite

A slim, **read-only** Home Assistant integration for TP-Link Deco mesh Wi-Fi.

It reads three things and nothing else:

| What | Entities |
|---|---|
| **Units** | `binary_sensor.<unit>_mesh` (online in the mesh), `binary_sensor.<main unit>_internet` |
| **Signal** | `sensor.<unit>_backhaul_signal_2_4_ghz` / `_5_ghz`: the signal level of each satellite's wireless link back into the mesh, as the Deco reports it (diagnostic) |
| **Wi-Fi** | `binary_sensor.deco_mesh_main_wifi`, `..._guest_wifi`, `..._iot_wifi` (on/off only) |
| **Clients** | `sensor.deco_mesh_clients` (total, with a `clients` attribute listing name, IP, band and speed), plus counts per 2.4 GHz, 5 GHz and wired |
| **Traffic** | `sensor.deco_mesh_download` / `sensor.deco_mesh_upload` (sum of all clients) |

## What it deliberately does not do

- **No writes of any kind.** Every request is a `read` (plus the login itself). There is no reboot, no settings change and no client blocking.
- **No log download, no syslog forwarding.**
- **No SSIDs or Wi-Fi passwords are stored or exposed.** From the wireless config only the `enable` flags are kept.
- **No per-unit client polling.** Clients are read in one request for the whole mesh. Polling each unit separately is what briefly disturbs the backhaul on some firmware.
- **No extra Python packages.** It only uses `aiohttp` and `cryptography`, which ship with Home Assistant.
- Its own HTTP session with no cookie jar, so the Deco session cookie is never shared with anything else.

## Activity log

Every change appears in HA's **Activity** page (as "Deco …"), in the HA log, and as a `deco_lite_event` event (with `type` and `message`) for automations:

| type | Example |
|---|---|
| `new_device` | New device on the network: Unknown-ESP (192.168.68.99, 2.4 GHz) |
| `client_joined` / `client_left` | Jasper's phone connected (5 GHz) / Doorbell disconnected |
| `band_changed` | Jasper's phone switched from 5 GHz to 2.4 GHz |
| `unit_offline` / `unit_online` | Study Room went offline / Study Room is back online after 2 min (likely a reboot) |
| `unit_added` / `unit_removed` | Bedroom joined the mesh / disappeared from the mesh |
| `weak_signal` / `signal_recovered` | Bedroom: 5 GHz backhaul signal dropped to 1 |
| `internet_down` / `internet_up` | Internet is DOWN (reported by Living Room) |
| `wifi_changed` | Guest WiFi was turned on |

- **New devices:** Deco Lite remembers every device it has ever seen (stored in HA's `.storage`). Devices present at the very first start count as known, so you only get alerts for genuinely new ones.
- **Weak signal:** set the threshold under *Configure*. The default is 1, meaning a satellite at level 1 or lower is reported.
- **Traffic:** `sensor.deco_mesh_download` / `_upload` show the current total, with the five busiest devices as attributes. Each client in `sensor.deco_mesh_clients` also has its own speed. Traffic is shown as sensors rather than in Activity, because it changes every poll.

For more detail in the log file:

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
4. Optionally, under *Configure*, set the polling interval (default 60 s, minimum 30 s) and the weak-signal threshold.

## Good to know

- **Why the owner account?** The Deco's local login only accepts the owner password; manager accounts only work through TP-Link's cloud in the Deco app, so an integration can't use them. The practical setup is: Deco Lite uses the owner password, and you use a **manager** account in the Deco app day to day, so the two never kick each other out.
- **Owner session:** only one owner login can be active at a time. If you open the Deco app as the owner, Deco Lite gets logged out. It logs in again on the next poll, and if the Deco keeps refusing it, HA shows a *re-authenticate* prompt. Use a separate **manager** account in the Deco app for yourself.
- **Legacy firmware:** some older firmware (e.g. certain Deco S7 versions) uses a different, legacy web login. Deco Lite shows "unsupported firmware" for those rather than guessing.
- **New units** appear after reloading the integration.

## Credits

The login and request-encryption protocol is adapted from
[dkwolf1/ha-deco](https://github.com/dkwolf1/ha-deco), originally
[amosyuen/ha-tplink-deco](https://github.com/amosyuen/ha-tplink-deco) (MIT, see `LICENSE.upstream`).
