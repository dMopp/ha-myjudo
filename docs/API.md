# JU-Control cloud interface: what is known

JUDO does not document this interface. Everything here comes from the JU-Control
web app (www.ju-control.app, files `config/config.js`, `js/connection.js`,
`js/ParameterController.js`, `js/login.js`, `js/deviceDataConverter.js`), from the
community project [getjudo](https://github.com/www-ShapeLabs-de/Judo-i-soft-save-plus-to-mqtt-bridge)
and from one live i-soft (`0x32`). It can change at any time.

## Which devices

This integration was written for devices with JUDO's **older connectivity module**,
which reports to the cloud described here. It was tested with an i-soft (`0x32`).

JUDO's newer **Connectivity-Modul WLAN** has a documented local REST API
([command reference](https://judo.eu/app/uploads/2024/11/API-KOMMANDOZEILEN.pdf)),
used for example by [judo_rest_api](https://github.com/OStrama/judo_rest_api).
For such devices a local integration is usually the better choice. Whether they
also show up in this cloud has not been tested.

## Servers

| Server | Used for |
| --- | --- |
| `https://www.myjudo.eu/interface/` (port 443) | JU-Control app, ju-control.app, old myjudo.eu website; called `knm` in the web app. **This integration.** |
| `https://www.my-judo.com:8124/` | Older JUDO Manager accounts and OptiSoft devices (`judo` in the web app) |
| `https://myjudo.app/api/` | Service functions (`serviceAPI` in the web app) |

On the tested device, the connectivity module itself talks TLS to
`conel-ewac.judo.eu` on port **8585** (DNS round robin over two addresses). This
link is separate from the interface above: if the device shows as offline in the
cloud, check this one. In the local network the module reports a DHCP host name
of `EWAC` plus the last six digits of its MAC address.

## Requests

All requests are `GET` with query parameters; answers are JSON with
`"status": "ok"` or `"status": "error"` and a text in `data`.

### Login

```
group=register  command=login  name=login
user=<username>  password=<md5 of password, hex>
role=customer  application=JC  language=<de|en|...>
```

- Answer: `{"status": "ok", "token": "..."}`.
- The password is only accepted as MD5 hash; the web app hashes it the same way.
  A plain password login (`loginNoHash`) exists only for the `judo` server, not
  for this one.
- `application=JC` is what the JU-Control app sends (`APPLICATION_NAME = "JC"`).
  The older getjudo script sent `nohash=Service` instead; the server answers both.
- The integration leaves out `language`: what it changes is unknown, and the
  token check below relies on the exact answer text.
- A wrong login answers `{"status": "error", "data": "Login fehlgeschlagen"}`.
- During JUDO's server maintenance (2026-11-06 to 2026-11-09) valid logins were
  rejected for hours. A rejected login is therefore not necessarily a wrong
  password: the integration retries for an hour before asking for it again.

### Token

Every other request carries `token=<token>` and `group=register`. An expired
token answers `{"status": "error", "data": "login failed"}`; log in again and
repeat the request once.

### `command=get device data`

`data` is a list, one entry per device:

| Field | Meaning |
| --- | --- |
| `serialnumber` | Serial number, key for all other requests |
| `status` | `online` / `offline`: connection of the device to the cloud |
| `data[0].da`, `data[0].dt` | Device address and type, needed for `write data` |
| `data[0].sv`, `data[0].hv` | Software and hardware version |
| `data[0].data` | Registers: `{"<index>": {"data": "<hex>"}}`, plus `lu` (last update, German local time without offset) |

Water scenes, next to `data` in the device entry (see [Water scenes](#water-scenes)):

| Field | Meaning |
| --- | --- |
| `waterscene` | Active scene: `normal`, `shower`, `watering`, `heaterfilling`, `washing`; empty or `null` counts as `normal` |
| `disable_time` | End of the active scene, Unix time; empty in normal operation |
| `waterscene_normal` | Hardness of normal operation, °dH |
| `hardness_shower`, `hardness_watering`, `hardness_heater`, `hardness_washing` | Hardness of each scene, °dH |
| `waterscene_time`, `waterscene_time_garden`, `waterscene_time_heater`, `waterscene_time_washing` | Duration of the shower, watering, heater filling and washing scene in hours; `null` if never set |

Seen but not used and not verified: `bct` (bus type, e.g. `rs485`), `installation_date`,
`sleepmode_time`, `holiday_mode`, `utc_offset`, `auto_time_change`.

### `command=get error messages`

List of messages for all devices, newest first: `serialnumber`, `type`
(`w` warning, `e` error), `error` (code), `ts_sort` (`YYYY-MM-DD HH:MM:SS.ffffff`,
German local time). The integration translates the known codes, see
`scripts/gen_translations.py`.

### `command=write data`

```
serial_number=<serial>  dt=<dt>  da=<da>  index=<index>  data=<hex or empty>  role=customer
```

| Index | Action | `data` |
| --- | --- | --- |
| 60 | Desired water hardness | 8 bit, °dH |
| 65 | Start regeneration | empty |
| 72 / 73 | Close / open leakage protection valve | empty |
| 74 | Max. withdrawal time | 16 bit little endian, minutes |
| 75 | Max. water flow | 16 bit little endian, L/h |
| 76 | Max. withdrawal quantity | 16 bit little endian, L |
| 77 | Holiday mode (settings byte, register 792 chars 38–40) | First `3` mode 1, `5` mode 2 or `9` shut off, then after 3.5 s an empty write starts it; the app sends `2` / `4` / `8` when only the variant is changed (not tested) |
| 94 | Salt supply | 16 bit little endian, grams; see *Refilling salt* |
| 171 | Sleep mode | first the hours, then an empty write starts it |

The app ends a running holiday mode (any variant) or sleep mode with index 73.
Sending 73 in other cases can reopen a valve the leakage protection closed after
an alarm.

The app offers this holiday mode for the safe models, but not for the i-soft,
i-soft TGA, i-soft@home, i-soft K and i-soft C (`html/geraeteansicht/`). The page
of the i-soft PRO has a holiday setting of its own. On an i-soft
(`0x32`, 2026-12-25) the cloud accepted all three variants, each followed by the
empty write, but reported no reaction of the device within 2.5 to 3 minutes; the
same for mode 1 without the empty write. Starting and ending it on a safe model
is taken from the app and not tested.

The same models have no valve button in the app. On the same i-soft, index 72 set
the "valve closed" bit in register 792 within 21 seconds, but with a tap open the
water kept running: 226 to 243 L/h, with the meter still counting. The bit is
therefore no proof of a closed valve, and the integration offers no valve for
these models.

### Refilling salt

The JU-Control app has no own command for a refill; it writes the new supply to
index 94 (`js/knm_config.js`, `salz_nachfuellen` and `nachfuellen_bestaetigen`;
choices in `html/geraeteansicht/i-soft.html`):

- The current supply is the first 16 bit of register 94 in grams, taken in whole
  kg rounded down (`parseInt`).
- The refilled amount is 5 to 50 kg in steps of 5 kg, or 25 kg from its own
  button.
- The container holds 50 kg, on the i-soft K family (`dt` 0x42, 0x43, 0x50,
  0x51, 0x54, 0x67 in `js/deviceList.js`) 25 kg. Above 45 kg (20 kg) the app only
  says "Salzbehälter voll" and writes nothing.
- If supply plus amount exceeds the container, the app offers the largest
  amount, counted down from 45 kg (20 kg) in 5 kg steps, that still fits, and
  writes it once confirmed.
- Otherwise it writes `(supply + amount) × 1000` g as 16 bit little endian.

The integration's `refill_salt` action does the same, but refuses an amount
that does not fit instead of asking, and names the largest amount that fits.
That is the app's offer, except for an almost empty 25 kg container, where the
app offers 20 kg although 25 kg fit.

### Water scenes

The JU-Control web app (`js/knm_config.js`) starts a water scene with
`write data` to the scene's own index and three extra parameters:

```
index=<201-205>  data=<hardness, °dH, see below>  action=<scene>  sleeptime=<hours>  disable_time=<end, Unix time>
```

| Index | `action` | Hardness from | Duration from |
| --- | --- | --- | --- |
| 201 | `normal` | `waterscene_normal` | none: `sleeptime` and `disable_time` empty |
| 202 | `shower` | `hardness_shower` | `waterscene_time` |
| 203 | `watering` | `hardness_watering` | `waterscene_time_garden` |
| 204 | `heaterfilling` | `hardness_heater` | `waterscene_time_heater` |
| 205 | `washing` | `hardness_washing` | `waterscene_time_washing` |

Without a duration the app uses 2 hours; without a scene hardness 4 (shower),
10 (watering) or 1 (heater filling, washing) °dH. It sends the same request a
second time after 5 seconds. Ending the scene at `disable_time` is left to the
device and the cloud; the app only shows the time remaining.

Seen on an i-soft (`0x32`, 2026-12-11): the device applies a scene within about
10 seconds (register 790 shows the scene hardness, `waterscene` the scene).
Garden watering also puts the leakage protection to sleep for `sleeptime` hours
(register 792 byte 9) and stores `sleeptime` as the sleep mode duration
(byte 19, `sleepmodusZeit` in the web app); switching back to normal ends the
sleep, the stored duration stays. Shower, heater filling and washing leave the
sleep mode alone.

The app sends the hardness of normal operation as hex without leading zero
(`5`, `c`), but a scene hardness in decimal (`6`, `10`). The integration does the
same. Tested on an i-soft: the cloud answers a scene hardness sent as hex
(`0A` for 10 °dH) with an HTTP error, `10` works.

`set_optisoft_waterscene` (`serialnumber`, `parameter=<scene>`, `time=<end>`)
is what the app sends for OptiSoft and i-soft plus devices; it is not used for
i-soft safe / safe+.

### Water scene settings

The hardness and duration of each scene are stored in the cloud, not on the
device. The app changes them with their own commands (`js/optiSoft_config.js`
`changeSceneHardness`, `js/knm_config.js`), each with the serial number and
`parameter`. The serial number goes as `serialnumber` for a hardness but as
`serial_number` for a duration; the cloud answers a duration sent with
`serialnumber` with an HTTP error (tested on an i-soft).

| Scene | Hardness (°dH, decimal) | Duration (hours) |
| --- | --- | --- |
| Shower | `set waterscene shower` | `set_waterscene_time` |
| Garden watering | `set waterscene watering` | `set_waterscene_time_garden` |
| Heater filling | `set waterscene heaterfilling` | `set_waterscene_time_heater` |
| Washing | `set waterscene washing` | `set_waterscene_time_washing` |

The app offers durations of 1 to 10 hours and hardnesses from 1 °dH up to the
raw water hardness, at least 10 °dH. It treats an unset or zero value as its
default (see [Water scenes](#water-scenes)); the integration does the same.

## Registers

Hex strings, little endian. Offsets are character positions in the string as
delivered, including a `n:` prefix some registers carry.

| Register | Chars | Value |
| --- | --- | --- |
| 7 | 0–4 | Hours to next service |
| 8 | 0–8 | Total water, L (i-soft safe) |
| 9 | 0–8 | Soft water, L (i-soft safe); total water, L (SOFTwell P) |
| 93 | 6–8 | Backup battery, %; all zeros if no battery is fitted |
| 94 | 0–4 / 4–8 | Salt supply, g / salt range, days |
| 790 | 18–20 / 34–38 / 54–56 | Desired water hardness / flow, L/h / raw water hardness |
| 791 | 2–4 / 62–66 | Regeneration running (low nibble) / regeneration count |
| 792 | 2–4 | Status bits: `0x80` leakage protection closed, `0x01` holiday mode running |
| 792 | 20–22 / 26–30 / 30–34 / 34–38 | Sleep mode hours / max. water flow / max. withdrawal quantity / max. withdrawal time |
| 792 | 38–40 | Settings bits: `0x02` / `0x04` / `0x08` holiday variant mode 1 / mode 2 / shut off, `0x20` / `0x40` small leakage message / automatic, `0x80` leakage protection disabled |

The holiday variant stays set in the settings byte after a holiday mode ended
(the JU-Control app ends it with index 73); only status bit `0x01` tells whether
it is running. Bit meanings are taken from the decoder of the JU-Control web app
(`js/_dataView.js`, `js/knm_config.js`).

A SOFTwell P has no leakage protection and no register 792; the integration
uses that to tell the two layouts apart.
