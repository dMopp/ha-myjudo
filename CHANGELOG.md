# Changelog

## [0.3.4] - 2026-12-04

### Fixed
- Hard water no longer drops by a litre now and then. It is total minus soft water, and the device does not always update both counters at the same time; Home Assistant took the short drop for a meter reset ("state class total_increasing, but its state is not strictly increasing"). The sensor now keeps its last value until the counters agree again, also across a restart of Home Assistant, and only follows a drop when total water drops too

## [0.3.3] - 2026-12-04

### Fixed
- Home Assistant now reloads the integration itself after the options or the password change (`OptionsFlowWithReload`). The integration's own update listener caused a second reload and the warning "has an update listener and should use it for scheduling a reload", which stops working in Home Assistant 2026.12 (#5)
- Gives up on connecting to the cloud after 10 s instead of 30 s while JUDO's servers accept no connections

### Changed
- Requires Home Assistant 2025.8 or newer
- README and setup dialog say that the integration was written for devices with JUDO's older connectivity module and point owners of the newer Connectivity-Modul WLAN to its local REST API
- New [docs/API.md](docs/API.md) with everything known about the JU-Control cloud interface: servers, login, requests, write commands and registers. README explains what to check when the device shows as offline

## [0.3.2] - 2026-11-11

### Changed
- Logs in the way JUDO's JU-Control app does (app key `JC`, no `nohash` field). The JU-Control app and ju-control.app use the same server as before (`www.myjudo.eu/interface/`), so entities, entity IDs and statistics stay unchanged and no reconfiguration is needed
- Texts now speak of the JU-Control cloud instead of myjudo.eu, which JUDO no longer maintains as a website

### Fixed
- A rejected login no longer stops the integration for good. During JUDO's server maintenance (2026-11-06 to 2026-11-09) the cloud rejected valid logins, the integration treated that as a wrong password and stayed unavailable until it was reloaded by hand. Now it keeps retrying, asks for the password only after logins have failed for an hour, and withdraws that prompt once a login works again

## [0.3.1] - 2026-11-04

### Fixed
- Switching holiday mode to "off" only reopens the valve when leaving the "lock" variant. Before, it always sent the open command, so leaving holiday mode 1 or 2 could reopen a valve that the leakage protection had closed after a leak alarm
- Setting the sleep mode to 0 only opens the valve when a sleep mode is running. Before, it always sent the open command, with the same risk of reopening a valve closed by the leakage protection

## [0.3.0] - 2026-11-04

### Changed
- **Breaking:** the integration domain is now `judo_myjudo` (folder `custom_components/judo_myjudo`) instead of `myjudo`, which is already used by another integration in the HACS catalog. To migrate an existing install: remove the JUDO myjudo integration in Home Assistant, delete `config/custom_components/myjudo`, update via HACS, restart and add the integration again. Entity IDs may change.

## [0.2.1] - 2026-11-03

### Fixed
- Diagnostics now also redact the config entry `title` and `unique_id`, which contain the myjudo.eu login name

## [0.2.0] - 2026-10-29

### Changed
- Renamed `JudoMessage.type` to `JudoMessage.msg_type` to avoid shadowing the built-in `type` function
- Added serial existence checks in `coordinator.py` (`async_write`, `set_optimistic`) and `entity.py` (`device` property, `has_value`) to prevent errors when device data is unavailable
- Fixed timezone handling in `_parse_local()` to properly handle both timezone-aware and timezone-naive datetime strings
- Updated `JudoMessageSensor` to return raw message code (e.g. `unknown_28`) for unrecognized message codes instead of "other"
- Updated diagnostic attributes in `JudoMessageSensor` to use `msg_type` instead of `type`

### Fixed
- Potential `TypeError` when accessing `JudoMessage.type` (now `msg_type`)
- Potential `KeyError` when serial is not present in coordinator data
- Timezone comparison errors when parsing datetime strings with mixed timezone awareness
