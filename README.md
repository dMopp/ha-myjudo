# JUDO myjudo for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Home Assistant 2026.3+](https://img.shields.io/badge/Home%20Assistant-2026.3%2B-18BCF2?logo=homeassistant&logoColor=white)](https://www.home-assistant.io)
[![Release](https://img.shields.io/github/v/release/dMopp/ha-myjudo)](https://github.com/dMopp/ha-myjudo/releases)
[![Validate](https://github.com/dMopp/ha-myjudo/actions/workflows/validate.yaml/badge.svg)](https://github.com/dMopp/ha-myjudo/actions/workflows/validate.yaml)
[![Tests](https://github.com/dMopp/ha-myjudo/actions/workflows/test.yaml/badge.svg)](https://github.com/dMopp/ha-myjudo/actions/workflows/test.yaml)
[![Quality Scale: Gold (self-assessed)](https://img.shields.io/badge/Quality%20Scale-Gold%20%28self--assessed%29-D4AF37)](custom_components/judo_myjudo/quality_scale.yaml)
[![Discord](https://img.shields.io/badge/Discord-Join-5865F2?logo=discord&logoColor=white)](https://discord.gg/zHqg7uDzJZ)

Unofficial Home Assistant integration for JUDO water softeners (e.g. **i-soft**, **i-soft safe**, **i-soft safe+**, **SOFTwell P**) that are connected to JUDO's **JU-Control** cloud, the same service the [JU-Control app](https://www.ju-control.app) uses.

No MQTT broker, no AppDaemon, no extra hardware: log in with your JU-Control account and the integration polls the cloud. The JU-Control app, ju-control.app and the older myjudo.eu website share the same login and server (`www.myjudo.eu/interface/`), so existing myjudo.eu accounts keep working.

Written for devices with JUDO's **older connectivity module**, which reports to the JU-Control cloud (tested with an i-soft). JUDO's newer **Connectivity-Modul WLAN** offers a documented local REST API; for such devices a local integration like [judo_rest_api](https://github.com/OStrama/judo_rest_api) is usually the better choice. Whether they work with this integration has not been tested. What is known about the cloud interface is collected in [docs/API.md](docs/API.md).

> Not affiliated with or endorsed by JUDO Wasseraufbereitung GmbH. JUDO and the JUDO logo are trademarks of their owner. The JU-Control cloud interface is undocumented and may change at any time.

## Supported devices

| Device | Status |
| --- | --- |
| i-soft | Tested; no shut-off valve or holiday mode |
| i-soft safe, i-soft safe+, i-soft K SAFE+, i-soft C SAFE | Should work, not tested; includes the shut-off valve and holiday mode |
| i-soft TGA, i-soft@home, i-soft K, i-soft C | Should work, not tested; no shut-off valve or holiday mode |
| SOFTwell P | Should work, not tested; no leakage protection |
| Devices with the newer Connectivity-Modul WLAN | Not tested; a local integration is usually the better choice (see above) |

If you use one of the untested devices, please [report](https://github.com/dMopp/ha-myjudo/issues) whether it works.

## Use cases

- Get a reminder before the salt runs out, or when the device reports a warning.
- Track the water consumption of your home in the energy dashboard.
- Switch the water scene by schedule, e.g. harder water while the garden is watered.
- Shut off the water while you are away, on models with a shut-off valve.

## Features

| Platform | Entities |
| --- | --- |
| Sensor | Total / soft / hard water (energy dashboard ready), water flow, raw water hardness, salt range, days to next service, regeneration count, battery, last message (translated warning/error), time of last message, last regeneration, last device update |
| Number | Desired water hardness, salt supply, sleep mode (hours), max. water flow, max. withdrawal quantity, max. withdrawal time, hardness and duration of each water scene |
| Valve | Leakage protection (the device's shut-off valve) open/close; only on models with a shut-off valve, such as the i-soft safe |
| Select | Holiday mode (off, shut off water, mode 1, mode 2; only on models with a holiday mode, such as the i-soft safe), water scene (normal mode, shower, garden irrigation, heating system filling, washing) |
| Button | Start regeneration, end leakage alarm (only on models without a shut-off valve; the others use the valve) |
| Binary sensor | Cloud connection, regeneration running |

A water scene is started with its hardness and duration, the same way the JU-Control app starts it. Both are shared with the app and can be changed on either side: in Home Assistant they are configuration entities of the device (e.g. *Water scene hardness (shower)*, *Water scene duration (shower)*; 1–10 hours, 2 hours if never set). Like in the app, *garden irrigation* puts the leakage protection to sleep for that time so it does not shut off the water while you water the garden, and the device keeps that time as its sleep mode duration.

To start a scene from an automation or script, use the standard *Select: Select option* action:

```yaml
action: select.select_option
target:
  entity_id: select.judo_water_scene
data:
  option: watering  # normal, shower, watering, heater_filling, washing
```

*Last device update* is disabled by default because it changes about every minute; enable it in the entity settings if you need it.

Entities are only created for values your device reports (e.g. the battery only if a backup battery is fitted). Values and devices that show up later are added without a reload. Several devices on one account are supported.

All texts are in English and German, using the terms of the JU-Control app (*Wunschwasserhärte*, *Salzvorrat*, *Sleepmodus*, *Wasserszene*, …).

## Actions

### Refill salt (`judo_myjudo.refill_salt`)

After filling salt into the container, enter the amount and the integration adds it to the salt supply, the same way the JU-Control app does: the current supply in whole kg (rounded down) plus the refilled amount, 5 to 50 kg in steps of 5 kg. The container holds 50 kg (25 kg on an i-soft K). If it already holds more than 45 kg (20 kg), the action refuses with *salt container full*; if the amount does not fit, it refuses and names the largest amount that does. To set the supply to an exact value instead, use the *Salt supply* number entity.

```yaml
action: judo_myjudo.refill_salt
data:
  device_id: 0123456789abcdef0123456789abcdef  # pick the JUDO device in the action editor
  amount: 25
```

## Examples

Remind you to refill salt when the supply lasts less than two weeks:

```yaml
alias: Softener salt reminder
triggers:
  - trigger: numeric_state
    entity_id: sensor.judo_salt_range
    below: 14
actions:
  - action: persistent_notification.create
    data:
      title: Water softener
      message: The salt lasts less than two weeks. Please refill.
```

Start the garden irrigation scene every morning, for the duration set for the scene:

```yaml
alias: Garden irrigation water
triggers:
  - trigger: time
    at: "05:30:00"
actions:
  - action: select.select_option
    target:
      entity_id: select.judo_water_scene
    data:
      option: watering
```

Your entity IDs can differ, e.g. if Home Assistant runs in another language.

## Installation

### HACS

JUDO myjudo is in the HACS default store, no custom repository needed.

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dMopp&repository=ha-myjudo&category=integration)

1. Click the button above, or search HACS for **JUDO myjudo**.
2. Install it and restart Home Assistant.
3. *Settings → Devices & services → Add integration → JUDO myjudo*.

If you added this repository as a custom repository before it was in the store, you can remove that entry in HACS → ⋮ → *Custom repositories*; the installed integration keeps working.

### Manual

Copy `custom_components/judo_myjudo` into your `config/custom_components` folder and restart Home Assistant.

## Setup

If Home Assistant finds the connectivity module in your network (by its DHCP host name, which starts with `EWAC` on the tested device), it offers the integration under *Settings → Devices & services*. Otherwise add it by hand as described above.

Home Assistant asks for these when you add the integration:

| Field | Meaning |
| --- | --- |
| Username | The login name of your JU-Control account, as used in the JU-Control app. |
| Password | The password of that account. |
| Model | Leave on *Automatic* if unsure; it can be changed later in the options. |

If you change the password of your JU-Control account, enter the new one with *Reconfigure* in the menu (⋮) of the entry. For another account, add the integration again.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| Model | Automatic | Selects which registers are read: *i-soft safe / safe+* or *SOFTwell P*. Automatic detects a SOFTwell P by its missing leakage protection data. |
| Sodium in raw water | 0 mg/L | If set, desired water hardness values that would push sodium over the limit are refused. Ask your water supplier. 0 disables the check. |
| Sodium limit | 200 mg/L | Legal limit in Germany. |

## Update interval

The JU-Control cloud is polled every 60 seconds, about as often as the tested device reports to it. Following the Home Assistant integration rules, the interval is not an option of the integration: Home Assistant has its own built-in way to set any interval, and it works the same for every polling integration.

To poll less often (or at times of your choice):

1. *Settings → Devices & services → JUDO myjudo*, open the menu (⋮) of the entry, *System options*, and turn off *Enable polling for updates*.
2. Create an automation with a *Time pattern* trigger, e.g. minutes `/5` for every 5 minutes, and the action *Update entity* (`homeassistant.update_entity`) on any one JUDO entity. One call refreshes all entities of the account.

For an extra update in between, call the same action by hand or from any other automation.

Daily or monthly consumption: create a *Utility meter* helper on the *Total water* sensor.

## Login problems and cloud maintenance

The cloud also rejects valid logins while JUDO maintains its servers. The integration therefore keeps retrying (every 5 minutes; more often while Home Assistant is still setting it up) and asks for the password again only after an hour (a notice appears under *Settings → Devices & services*). As soon as a login works again, the entities come back by themselves and an open password prompt is withdrawn.

## Device shows as offline

*Cloud connection* off means the device itself has lost its link to JUDO, not Home Assistant. On the tested device, the connectivity module talks TLS to `conel-ewac.judo.eu` on port 8585. If the JU-Control app shows the device as offline too, check that a firewall lets this through; strict firewalls have been seen dropping the connection because the module announces a very small TCP window.

## Known limitations

- **Cloud only:** without an internet connection or while JUDO's servers are down, all entities are unavailable.
- **Offline device:** while the device has no connection to JUDO, its entities keep the last values the cloud knows. Check *Cloud connection* in automations that rely on current values.
- **Shut-off valve:** only the safe models can shut off the water. The others only report and end leakage alarms.
- **Last regeneration:** the cloud does not report it. Home Assistant detects it from the regeneration count, so it stays empty until the first regeneration after setup.

### Late answers from the cloud

The cloud reports a changed setting only with the device's next message, about a minute later. For the sleep mode and the holiday mode, Home Assistant keeps showing the value you set for 90 seconds. A change made in the JU-Control app or on the device within that time shows up correspondingly later. The leakage protection valve always shows what the cloud reports.

## Removing a device

A device that is no longer on your JU-Control account becomes unavailable but is not deleted by itself, because the cloud sometimes leaves out data for a moment. To delete it, open its device page and choose *Delete* in the menu (⋮). If the device comes back later, reload the integration.

## Removing the integration

1. *Settings → Devices & services → JUDO myjudo*, open the menu (⋮) of the entry and choose *Delete*.
2. To remove the files too, open **JUDO myjudo** in HACS, choose *Remove* in the menu (⋮) and restart Home Assistant. After a manual installation, delete `config/custom_components/judo_myjudo` instead.

Settings on the device and in your JU-Control account stay as they are.

## Migrating from the getjudo AppDaemon/MQTT script

1. Install this integration; it creates new entities next to the old MQTT ones.
2. Update automations, dashboards and the energy dashboard to the new entities.
3. Stop the script and delete the old MQTT device. To keep long-term statistics, rename the new *Total water* entity to the old entity ID after the old entity is gone.

## Credits

Register map and commands are based on the community project [Judo-i-soft-save-plus-to-mqtt-bridge](https://github.com/www-ShapeLabs-de/Judo-i-soft-save-plus-to-mqtt-bridge) (getjudo) by ShapeLabs, which reverse-engineered the cloud interface. Login and register decoding were checked against the JU-Control web app. No code from either is included.

Written with the help of an AI assistant.

## License

MIT
