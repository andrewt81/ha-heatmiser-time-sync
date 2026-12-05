# Heatmiser WiFi Time Sync

Home Assistant custom integration that synchronises the clock of legacy
Heatmiser Wi-Fi thermostats with Home Assistant's local time.

It supports multiple thermostats (including four independent devices), runs at
startup and periodically, and provides a manual sync button plus a last-sync
sensor for every thermostat.

## Why this tool exists

These thermostats are old (released in 2011) but works still very well, until they are fully working i cannot justify an additional expense for a newer device with the exact same features. Only drawback is Wifi speed limited to 802.11b and requires a separate wifi ssid/ap to not  bottleneck modern devices with latency. In my home they stay fine in an isolated VLAN/Dedicated Wifi AP together with Tuya crap

This tool was originally developed for clock synchronisation. Home
Assistant already provides all the statistics, history, and data visualisation
needed for day-to-day monitoring, so duplicating the original project's
database and web interface would add unnecessary complexity.

For remote control of a single thermostat, the existing
[`heatmiser_wifi_ha`](https://github.com/iainbullock/heatmiser_wifi_ha) Home
Assistant integration can be used. When multiple thermostats must be
controlled, the recommended approach is to use HomeKit with
[`homebridge-heatmiser-ib`](https://github.com/iainbullock/homebridge-heatmiser-ib).
Clock synchronisation remains the default. Native heating controls and schedule
editing are an optional, independent feature.

## Supported devices

- PRT-TS WiFi / PRT-TS WiFi RF
- PRTHW-TS WiFi / PRTHW-TS WiFi RF
- PRT-ETS WiFi

It does **not** support Heatmiser Neo, DT-TS WiFi, Multi-Link, Netmonitor, or
wired-only models.

## Installation with HACS

1. In HACS, open **Integrations**.
2. Open the menu and choose **Custom repositories**.
3. Add this repository URL and select category **Integration**.
4. Install **Heatmiser WiFi Time Sync** and restart Home Assistant.
5. Go to **Settings > Devices & services > Add integration** and search for
   **Heatmiser WiFi Time Sync**.
6. Add each thermostat separately. Repeat the flow four times for four devices.

The default TCP port is `8068`; the default PIN is `0000`. The PIN is stored in
the Home Assistant config entry and is never exposed as an entity attribute.

## Behaviour

- Synchronises once when Home Assistant starts (configurable).
- Repeats every 6 hours by default (configurable from 1 to 168 hours).
- Uses Home Assistant's configured timezone, including DST changes.
- Continues operating other thermostats if one device is offline.
- Exposes a **Synchronise clock** button and a **Last successful sync** sensor.

## Optional thermostat controls

For each device, open the integration's **Configure** screen and enable
**Thermostat and schedule controls**. Existing entries default to clock sync only.
The climate entity shows the active probe temperature, target, heating state
and native switching differential. The differential and operating mode remain
configurable only on the physical thermostat.

Open **Configure → Heating program** to read and edit the thermostat's current
program. Enter one period per line (for example `06:30 = 20`) in the device's
temperature unit. You can edit up to eight setpoint changes per day or day group:
up to four native lines and up to four additional lines prefixed with `+`
(for example, `+ 09:00 = 18`). Keep at least one native line in each group that
has additional lines. Enter all lines in chronological order.
The editor uses the device's existing 7-day or 5+2-day program mode. Setpoints
are whole degrees. Manual target changes use the thermostat's native override
behavior and do not rewrite the schedule. The integration does not control hot
water or switch the heating relay directly.

Only the native lines are written to the thermostat. Home Assistant checks
additional lines about once a minute, skips standby, frost, holiday and
timed holds, and applies the current additional slot after reconnecting if
it has not already applied it. It does not replay missed slots or write
continuously. After a Home Assistant restart or integration reload, the
current additional slot may be applied again, replacing a manual setpoint.
The thermostat runs its saved native schedule even when Home Assistant is
offline; the last setpoint remains subject to the thermostat's own program.

## Credits and licence

This fork was developed with ChatGPT for the design, implementation,
documentation, and initial validation of the Home Assistant integration.

The Heatmiser V3 protocol implementation is derived from Alexander
Thoukydides' GPL-3.0 `heatmiser-wifi` project:
https://github.com/thoukydides/heatmiser-wifi

This project is therefore licensed under GPL-3.0-or-later.
