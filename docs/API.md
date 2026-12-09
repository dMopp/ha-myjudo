# JU-Control cloud interface: what is known

JUDO does not document this interface. Everything here comes from the JU-Control
web app (www.ju-control.app, files `config/config.js`, `js/connection.js`,
`js/ParameterController.js`, `js/login.js`, `js/deviceDataConverter.js`), from the
community project [getjudo](https://github.com/www-ShapeLabs-de/Judo-i-soft-save-plus-to-mqtt-bridge)
and from one live i-soft safe. It can change at any time.

## Which devices

This integration was written for devices with JUDO's **older connectivity module**,
which reports to the cloud described here. It was tested with an i-soft safe.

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
cloud, check this one.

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

Seen but not used and not verified: `bct` (bus type, e.g. `rs485`), `installation_date`,
`waterscene*` and `hardness_*` (water scenes of the app), `sleepmode_time`,
`holiday_mode`, `utc_offset`, `auto_time_change`.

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
| 60 | Target hardness | 8 bit, °dH |
| 65 | Start regeneration | empty |
| 72 / 73 | Close / open leakage protection valve | empty |
| 74 | Max. extraction time | 16 bit little endian, minutes |
| 75 | Max. flow | 16 bit little endian, L/h |
| 76 | Max. extraction quantity | 16 bit little endian, L |
| 77 | Holiday mode (settings byte, register 792 chars 38–40) | Start: `3` mode 1, `5` mode 2, `9` shut off; the app sends `2` / `4` / `8` when only the variant is changed (not tested) |
| 94 | Salt stock | 16 bit little endian, grams |
| 171 | Sleep mode | first the hours, then an empty write starts it |

Leaving holiday mode "shut off" or a running sleep mode needs index 73 first.
Sending 73 in other cases can reopen a valve the leakage protection closed after
an alarm.

## Registers

Hex strings, little endian. Offsets are character positions in the string as
delivered, including a `n:` prefix some registers carry.

| Register | Chars | Value |
| --- | --- | --- |
| 7 | 0–4 | Hours to next service |
| 8 | 0–8 | Total water, L (i-soft safe) |
| 9 | 0–8 | Soft water, L (i-soft safe); total water, L (SOFTwell P) |
| 93 | 6–8 | Backup battery, %; all zeros if no battery is fitted |
| 94 | 0–4 / 4–8 | Salt stock, g / salt range, days |
| 790 | 18–20 / 34–38 / 54–56 | Target hardness / flow, L/h / raw water hardness |
| 791 | 2–4 / 62–66 | Regeneration running (low nibble) / regeneration count |
| 792 | 2–4 | Status bits: `0x80` leakage protection closed, `0x01` holiday mode running |
| 792 | 20–22 / 26–30 / 30–34 / 34–38 | Sleep mode hours / max. flow / max. quantity / max. time |
| 792 | 38–40 | Settings bits: `0x02` / `0x04` / `0x08` holiday variant mode 1 / mode 2 / shut off, `0x20` / `0x40` small leakage message / automatic, `0x80` leakage protection disabled |

The holiday variant stays set in the settings byte after a holiday mode ended
(the JU-Control app ends it with index 73); only status bit `0x01` tells whether
it is running. Bit meanings are taken from the decoder of the JU-Control web app
(`js/_dataView.js`, `js/knm_config.js`).

A SOFTwell P has no leakage protection and no register 792; the integration
uses that to tell the two layouts apart.
