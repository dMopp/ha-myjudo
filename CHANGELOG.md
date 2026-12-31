# Changelog

All notable changes to this integration. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions follow
[Semantic Versioning](https://semver.org/). Each version's section is also its
release note.

## [Unreleased]

### Added
- README: badge for the Integration Quality Scale (Gold, self-assessed), with the status of every rule in `quality_scale.yaml`.

### Changed
- The cloud is polled every 60 seconds instead of every 30. The tested device reports only once a minute, so half of the requests brought nothing new. A change can show up to 30 seconds later than before.

## [0.9.0] - 2026-12-30

### Added
- A device that is no longer on your JU-Control account can be deleted on its device page. Before, it stayed in Home Assistant with unavailable entities.
- Home Assistant finds JUDO's older connectivity module in your network and offers to set up the integration. You still log in with your JU-Control account.
- The password can be changed at any time with *Reconfigure* in the menu (⋮) of the entry, without waiting for Home Assistant to ask for it.
- README: supported devices, use cases, automation examples, known limitations and the fields asked for during setup.

### Changed
- If the cloud leaves out a single value, its entity now shows *unknown* instead of *unavailable*. *Unavailable* now means that the cloud cannot be reached or the device is not reported. Check automations that react to `unavailable`.
- While the cloud does not report whether the sleep mode or holiday mode is running, ending it is refused with a message. The same goes for changing the desired water hardness while a sodium check is set up and the raw water hardness is missing.
- *Last device update* is disabled by default for new installations, because it changes about every minute. Existing installations keep it.

## [0.8.0] - 2026-12-25

### ⚠️ BREAKING CHANGE ⚠️

> [!CAUTION]
> **The *Leakage protection* valve is REMOVED on models without a shut-off valve:**
> **i-soft, i-soft TGA, i-soft@home, i-soft K and i-soft C.**
>
> In a test with an open tap, an i-soft reported the valve as closed, but
> **the water kept running.** The JU-Control app has no valve button for these
> models either.
>
> **Before you update:**
> 1. Remove `valve.…_leakage_protection` from your automations, scripts and dashboards.
> 2. **These models cannot shut off your water from Home Assistant.** Close the main water valve by hand when you are away.
>
> The i-soft safe, i-soft safe+, i-soft K SAFE+ and i-soft C SAFE keep the valve.

### Added
- Button *End leakage alarm* on models without a shut-off valve. It sends the same command as *Leckagealarm beenden* in the JU-Control app. Like there, it also ends a running sleep mode.

### Removed
- The *Leakage protection* valve on models without a shut-off valve. Leakage alarms still show in the *Last message* sensor.

## [0.7.0] - 2026-12-25

### ⚠️ BREAKING CHANGE ⚠️

> [!CAUTION]
> **The *Holiday mode* select is REMOVED on models without a holiday mode:**
> **i-soft, i-soft TGA, i-soft@home, i-soft K and i-soft C.**
>
> The JU-Control app has no holiday mode for these models either. In a test, an
> i-soft did not react to the commands: **the select did not shut off the water.**
>
> **Before you update:**
> 1. Remove `select.…_holiday_mode` from your automations, scripts and dashboards.
> 2. **Do not rely on it to protect your home while you are away.** Close the main water valve by hand.
>
> The i-soft safe, i-soft safe+, i-soft K SAFE+ and i-soft C SAFE keep the select. There, **ending mode 1 or 2 now opens the valve** (see below).

### Fixed
- Holiday mode: it is now started the way the JU-Control app does, with a second command after the variant is selected. Before, only the variant was selected. Not tested on a safe model yet; feedback from owners of an i-soft safe or safe+ is welcome (#9).
- Holiday mode: ending mode 1 or 2 now sends the command to open the valve, as the app does. Once the cloud reports that the leakage protection closed the valve during the holiday, which can take about a minute, ending mode 1 or 2 leaves it closed; open it with the valve entity.

### Changed
- Documentation: the integration was tested with an i-soft, not an i-soft safe.

## [0.6.4] - 2026-12-25

### Fixed
- Holiday mode: switching from *shut off water* to mode 1 or 2 now opens the valve first. Before, the command to open it was never sent, also not when the holiday mode was switched off afterwards.
- Sleep mode and holiday mode: switching them off shortly after switching them on works even while the cloud still reports the old state. Before, the command to open the valve could be missing.
- An answer of the cloud without the leakage protection data no longer makes *Total water* jump to the soft water value and back, which the statistics counted as consumption. Only the very first answer after adding a device still has to be complete.
- With debug logging on, an HTTP or connection error of the cloud could write the user name, the password hash or the token to the log. If you have shared such a log, change your JU-Control password.
- Entities missing after a start with an incomplete answer appear with the next complete one, without a reload. This also adds new devices of the account.
- An unreadable entry in the message log, or a login rejected while reading it, no longer makes all entities unavailable.
- Spaces around the user name are removed before logging in.

### Changed
- After a rejected login a running integration waits 5 minutes before the next try instead of 30 seconds.
- The sleep mode and the holiday mode keep the value set in Home Assistant for 90 seconds, as the cloud reports it late.
- README: how to remove the integration.
- Tests run on the oldest supported Home Assistant (2026.3) as well as the current one, with at least 95 % coverage.
- The integration passes `mypy --strict` (quality scale rule *strict-typing*), checked in CI.
- Lint, typing and test tools are pinned to exact versions that Dependabot keeps up to date.
- Release tags are annotated.

## [0.6.3] - 2026-12-21

### Added
- README: how to poll the cloud less often with Home Assistant's own polling switch and an automation (#20).
- The manifest names its category (*Water → Water treatment*).

### Changed
- Internal clean-up: the hard water and last regeneration sensors share their tracking code; tests share one cloud client. The test workflow installs Home Assistant's own dependency versions, so new releases of its libraries no longer break the tests.

## [0.6.2] - 2026-12-20

### Changed
- Releases now include a ZIP of the integration, so HACS downloads a single file instead of the repository's files one by one.

## [0.6.1] - 2026-12-16

### Fixed
- The minimum Home Assistant version is now 2026.3. The integration needs Python 3.14 and never loaded on older versions.

## [0.6.0] - 2026-12-11

### Added
- **Refill salt** action (`judo_myjudo.refill_salt`): enter the amount filled into the salt container and the integration adds it to the salt supply, calculated the way the JU-Control app does it: the current supply in whole kg (rounded down) plus 5 to 50 kg in steps of 5 kg. The container holds 50 kg, on an i-soft K or i-soft K SAFE+ 25 kg. Like in the app, a full container (more than 45 kg, i-soft K 20 kg) is refused, and an amount that does not fit is refused with the largest amount that would. See the README for an example. Tested on an i-soft
- The attributes of *Last message* (message type, message code, message ID) and *Last regeneration* (regeneration count) have translated names, and the message type shows as *Warning* or *Error*. Before, the details dialog showed them in English ("Msg type") in every language. Tested on an i-soft

### Changed
- **Names follow the JU-Control app.** Names, messages, errors and dialogs use the app's terms in German and English; where the app has no name of its own (e.g. *Weichwassermenge*), it is formed from them. Only the names shown change: entity IDs, statistics and names you set yourself stay as they are.

  | Entity or state | English before → now | German before → now |
  | --- | --- | --- |
  | Target hardness | → *Desired water hardness* | *Wunschwasserhärte* (unchanged) |
  | Salt stock | → *Salt supply* | *Salzvorrat* (unchanged) |
  | Sleep mode | (unchanged) | *Sleepmode* → *Sleepmodus* |
  | Max. flow | → *Max. water flow* | *Max. Durchfluss* → *Max. Wasserdurchfluss* |
  | Max. extraction quantity / time | → *Max. withdrawal quantity / time* | *Max. Entnahmemenge / -dauer* (unchanged) |
  | Shower hardness, Shower duration, … | → *Water scene hardness (shower)*, *Water scene duration (shower)*, … | *Härte Duschen*, *Dauer Duschen*, … → *Wasserszenenhärte (Duschen)*, *Wasserszenendauer (Duschen)*, … |
  | Total / soft / hard water | (unchanged) | *Gesamtwasser*, *Weichwasser*, *Hartwasser* → *Gesamtwassermenge*, *Weichwassermenge*, *Hartwassermenge* |
  | Water flow | (unchanged) | *Durchfluss* → *Wasserdurchfluss* |
  | Regenerations | → *Regeneration count* | *Regenerationen* → *Regenerationsanzahl* |
  | Last message time | (unchanged) | *Zeitpunkt letzte Meldung* → *Zeitpunkt der letzten Meldung* |
  | Water supply (valve) | → *Leakage protection* | *Wasserzufuhr* → *Leckageschutz* |
  | Holiday mode: shut off | → *Shut off water* | *Absperren* → *Wasser absperren* |
  | Water scene: normal operation, garden watering, heating filling | → *Normal mode*, *Garden irrigation*, *Heating system filling* | (unchanged) |
  | Message: salt shortage | → *Low salt* | (unchanged) |
  | Message: leakage protection in sleep mode | (unchanged) | *… im Sleepmode* → *… im Sleepmodus* |
  | Messages about limits of the leakage protection | *max. quantity / duration / flow* → *max. withdrawal quantity / withdrawal time / water flow* | *max. Durchfluss* → *max. Wasserdurchfluss* |
  | Message e_10 | *raw hardness below twice the target* → *raw water hardness below twice the desired water hardness* | *Rohhärte kleiner 2x Wunschhärte* → *Rohwasserhärte unter doppelter Wunschwasserhärte* |

- Release notes are taken from this changelog instead of a list of pull request titles
- Dependabot keeps the GitHub Actions and ruff up to date, weekly and only once a release is a week old. Updated now: actions/setup-python 7.1.0, ruff 0.17.7

### Fixed
- *Last message* failed with "provides state value 'unknown_…', which is not in the list of options" when the device reported a message code the integration has no text for (since 0.2.0). Such a message now shows as *Other message*, with its type and code in the attributes

### Security
- All GitHub Actions are pinned to a commit instead of a tag or branch, and workflows that only read the repository no longer keep the access token after checkout. `zizmor` finds nothing in the workflows. The integration itself still has no third-party dependencies

## [0.5.1] - 2026-12-11

### Fixed
- When the cloud answered a request with an HTTP error status, Home Assistant said "The JU-Control cloud could not be reached", although the cloud was up (seen on 2026-12-11 when it refused a command). Such answers now show "The JU-Control cloud refused the request", with the status code in the debug log. Gateway errors (502, 503, 504), which the cloud's proxy sends when the cloud itself does not answer, still count as not reachable, as do missing answers and timeouts. Setup and re-authentication keep showing the standard error

## [0.5.0] - 2026-12-11

### Added
- **Water scene** select (#13): shows the active water scene of the JU-Control app and switches it (normal operation, shower, garden watering, heating filling, washing). A scene is started with the hardness and duration set in the JU-Control app (2 hours if none is set), the same way the app starts it. Like in the app, garden watering puts the leakage protection to sleep for that time, and the device keeps that time as its sleep mode duration. Tested on an i-soft
- **Water scene settings** (#13): hardness and duration of each scene as configuration entities, stored in the cloud like the JU-Control app does it. Tested on an i-soft

### Fixed
- Target hardness is now sent like the JU-Control app does it, marked as the hardness of normal operation (`action=normal`, devices with water scenes only). Before, a hardness changed in Home Assistant was not taken over as the one of normal operation, so ending a water scene could restore an older hardness. Tested on an i-soft

## [0.4.1] - 2026-12-09

### Fixed
- Holiday mode showed "Holiday mode 1" (or 2 / shut off) after a holiday mode had ended, e.g. on an i-soft safe+ (#9). The device keeps the last variant in its settings; the integration now reads whether a holiday mode is running from the status bits, as the JU-Control app does
- The water supply valve showed as closed while holiday mode 1 or 2 was running. It now only counts as closed when the leakage protection has closed it

## [0.4.0] - 2026-12-09

Brought in line with Home Assistant's official integration rules (core `AGENTS.md`, the integration guidelines and the Integration Quality Scale).

### Changed
- **The update interval is no longer an option.** The cloud is polled every 30 seconds, as before by default. A custom interval set in the options is removed on the first start; for an extra update, call the *Update entity* action
- Error messages are fully translated. Before, they ended in an English detail from the cloud (e.g. "Server answered: …"); now they say whether the cloud could not be reached, refused the request or rejected the login. The details are in the debug log
- Setup and password dialogs explain each field

### Fixed
- The error shown when a device is no longer on the account had no text
- The *Last regeneration* sensor no longer raises an error on every update once its device is removed from the account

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

## [0.1.3] - 2026-10-28

### Changed
- The model can already be chosen when adding the integration

## [0.1.2] - 2026-10-28

### Changed
- Model selection instead of the SOFTwell P checkbox
- The battery sensor is only created when a backup battery is fitted

## [0.1.1] - 2026-10-28

### Changed
- Log in with the user name instead of the e-mail address
- JUDO logo as icon

## [0.1.0] - 2026-10-28

### Added
- First version: sensors, settings, valve, holiday mode and regeneration of JUDO water softeners through the myjudo.eu cloud

[0.9.0]: https://github.com/dMopp/ha-myjudo/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/dMopp/ha-myjudo/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/dMopp/ha-myjudo/compare/v0.6.4...v0.7.0
[0.6.4]: https://github.com/dMopp/ha-myjudo/compare/v0.6.3...v0.6.4
[0.6.3]: https://github.com/dMopp/ha-myjudo/compare/v0.6.2...v0.6.3
[0.6.2]: https://github.com/dMopp/ha-myjudo/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/dMopp/ha-myjudo/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/dMopp/ha-myjudo/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/dMopp/ha-myjudo/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/dMopp/ha-myjudo/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/dMopp/ha-myjudo/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/dMopp/ha-myjudo/compare/v0.3.4...v0.4.0
[0.3.4]: https://github.com/dMopp/ha-myjudo/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/dMopp/ha-myjudo/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/dMopp/ha-myjudo/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/dMopp/ha-myjudo/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/dMopp/ha-myjudo/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/dMopp/ha-myjudo/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/dMopp/ha-myjudo/compare/v0.1.3...v0.2.0
[0.1.3]: https://github.com/dMopp/ha-myjudo/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/dMopp/ha-myjudo/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/dMopp/ha-myjudo/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/dMopp/ha-myjudo/releases/tag/v0.1.0
