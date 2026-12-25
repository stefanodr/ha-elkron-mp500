# Elkron MP500 (IT500WEB) for Home Assistant

🇬🇧 English · 🇮🇹 [Italiano](README.it.md)

A **local** (no cloud) custom integration for **Elkron MP500** alarm panels with the **IT500WEB** network module. It shows the panel inputs as sensors, shows the system state, and lets you **arm and disarm the whole system** from Home Assistant.

Independent project: **not affiliated with or endorsed by Elkron/Urmet**. The IT500WEB protocol is not public; this integration is based on analysing the network traffic of Hi-Connect and of the module's Web Server. Use it at your own risk and test the commands with the system under your eyes before relying on them.

> Entity names and attributes are in Italian (`Ingresso N`, `Sistema`, `settori`, `sessioni_aperte`, `stato_grezzo`). The configuration screens are translated.

## What it does

- **Input sensors.** One binary sensor for every input the panel reports. The number is not fixed: it is read from the panel (4, 8, 16... inputs, wired and wireless), so it adapts to your installation.
- **Names.** If you give the Web Server user and password once, the integration reads the input and sector names from the panel. If an input has no name in the panel, or you give no credentials, it is simply called **Ingresso 1, Ingresso 2, ...** ("Input 1, 2..."), and you can rename it by hand in the options.
- **Sectors.** Each sensor has a `settori` attribute listing the sectors it belongs to (when read from the panel).
- **`Sistema` entity** (alarm control panel): `disarmed` / `armed_away` and the **arm** and **disarm** commands. In this version the **whole system** is always armed or disarmed.
- **Local.** No account or cloud. The module must be reachable on the network from Home Assistant.

## Disarm code (optional)

In **Settings → Devices & services → Elkron MP500 → Configure** you can set a 6-digit numeric code of your choice. It is not the panel's user or technician code: it only exists in Home Assistant. When set, Home Assistant asks for it before disarming (dashboard, scripts, voice assistants); arming stays code-free. Only a salted hash is stored. After 5 consecutive wrong codes, disarming is locked for 5 minutes. Tick "Remove the disarm code" to remove it.

This is a software gate: it does not protect against disarming from the app, the web UI or the panel keypad.

## Dashboard card (optional)

[`examples/dashboard_card.yaml`](examples/dashboard_card.yaml) is a ready-made card: a status display, ARM and DISARM buttons and a tile for every input with name, state and last change (tap a tile for its history). The display uses the *VT323* font from Google Fonts (the browser downloads it; offline it falls back to a monospace font). It needs four components installed first from HACS → Frontend: **button-card** (custom-cards/button-card), **stack-in-card** (custom-cards/stack-in-card), **card-mod** (thomasloven/lovelace-card-mod) and **Browser Mod** (thomasloven/hass-browser_mod; it also needs its integration). To use it: Dashboard → Edit → Add card → **Manual** → paste the file content. If your panel has fewer inputs, delete the extra tiles.

If you set a disarm code, DISARM opens a **numeric keypad** (services `elkron_mp500.keypad_press` and `keypad_submit`): the digits only live in the integration's memory and are dropped after 30 seconds. With the right code the popup closes by itself; with a wrong one it stays open and shows the error. If you set a disarm code it is checked, otherwise disarming goes through anyway. With no code set it disarms directly, after a confirmation.

## What it does NOT do (yet)

- **Partial** or per-sector arming, scenarios and outputs.
- The panel's event history.
- The panel's own user code is not used: the disarm code is the Home Assistant one only (see "Disarm code").

## Requirements

- An Elkron MP500 panel with an IT500WEB module on your network, preferably with a **fixed IP** (DHCP reservation on your router).
- A recent Home Assistant (tested on 2026.10; automatic tests on 2026.2).
- The module's TCP service on its default TCP port.

## Before you install: no cloud notifications while connected

While the integration is connected, the panel **stops sending notifications to the Elkron cloud** (e-mail and Hi-Connect/app push, for arming, disarming **and real alarms**): the panel reports `sendcloud: false` for as long as the local session is open. With the integration off or paused they come back. So do not rely on the Elkron app for intrusion alerts: use the **`event.elkron_mp500_allarme`** entity (`alarm_triggered`) or the `intrusion_alert` blueprint, which also work with partial arming. Pausing the connection (`switch.elkron_mp500_connessione`) restores the cloud notifications. Found by a user testing with a second client.

## Installation

### With HACS (recommended)
1. In HACS search for **Elkron MP500**.
2. Open the integration, **Download**, then **restart Home Assistant**.

If you cannot find it in the list (for example right after it was added to HACS, which can take up to 8 hours), add it as a custom repository:
1. HACS → three-dot menu → **Custom repositories**.
2. Paste this address in the "Repository" field:
   ```
   https://github.com/stefanodr/ha-elkron-mp500
   ```
   Category **Integration** → **Add**.
3. Search for **Elkron MP500**, download it and **restart Home Assistant**.

### Manual
1. Copy the `custom_components/elkron_mp500` folder into `/config/custom_components/` (replacing any older version).
2. **Restart Home Assistant.**

## Setup, step by step

1. **Settings → Devices & services → Add integration → Elkron MP500.**
2. Fill in:

| Field | What to enter |
|---|---|
| IT500WEB IP address | The module's IP (the one you open in the browser for the Web Server). |
| TCP port | The default one (leave it unless you changed it). |
| Polling interval | How often to read the state, in seconds. Default 10 s, min 1, max 300. |
| Web Server user / password | **Optional.** The same user and password you use on the module's web page. Used **once** to read the names; **not stored**. Leave empty to get "Ingresso N". |
| Plant code | **Optional.** 8 digits. Keep the factory value (pre-filled) if you did not change it. |
| Technical code | **Optional.** Keep the factory value (pre-filled) if you did not change it. |

3. Confirm. If the panel does not accept the codes you will see "The panel did not accept the plant code or technical code."

### Changing names, types, interval (options)
**Settings → Devices & services → Elkron MP500 → Configure:**
- **Input N name**: the name you prefer (it wins over the panel's name).
- **Input N type**: *Opening* (generic), *Door*, *Window* or *Motion*. It decides how the state reads (Open/Closed or Detected/Clear) and the icon.
- **Re-read names from the panel**: tick it and enter the Web Server user and password. Hand-typed names are replaced by the panel's.

### If you changed the factory codes
The *plant code* and *technical code* are those set on the panel (Hi-Connect uses them too). If setup rejects them, check you typed them correctly. To change them later, delete the entry and add it again.

## Living with the app, the Web Server and Hi-Connect

The panel accepts **one web login at a time** and writes every login to its history; in long tests, hundreds of logins a day made the panel's Web Server stop answering (power cycle needed). So the integration:
- makes **a single login and keeps it open**, like Hi-Connect, reading the state every 10 seconds (default) over the same connection; arming and disarming use that same session;
- checks before logging in whether somebody is already connected and, if so, does not even try;
- provides the **`switch.elkron_mp500_connessione`** switch: to use the **web page or the Android app** turn it off (the integration logs out and the entities become unavailable); it resumes by itself after 15 minutes, or when you turn it on again. The `elkron_mp500.pause` service lets you choose the minutes (useful in automations). Do the same for Hi-Connect;
- if a reading fails, shows the last valid state for 90 seconds, then the entities become unavailable;
- also makes a web login to read the names; it lasts less than a second and is closed immediately.

The switch has **`login_totali`** and **`contatore_dal`** attributes: logins made by the integration since you last reset the counter. After restarting the panel call the `elkron_mp500.reset_login_counter` service: that shows how many logins the panel can take. The switch also has `sessioni_web` (planned web sessions, whose login is not counted as extra). The `Sistema` entity has `sessioni_aperte` (sessions since Home Assistant started); with a held session it should stay low.

## Entities
Entity ids are fixed and do not change if you rename the inputs: `alarm_control_panel.elkron_mp500_sistema` and `binary_sensor.elkron_mp500_ingresso_1`, `..._2`, ... Use them in dashboards and automations.


- `binary_sensor.*ingresso_N*`: on (open/detected) = bit `02` of the value, off = closed. Attributes: `raw_state` (raw value), `allarme` (this input raised the alarm), `settori`.
- `alarm_control_panel.*sistema*`: `disarmed`, `armed_away`, **`triggered`** (alarm in progress: armed and at least one input flagged by the panel); with any other value (for example only some sectors armed from the app) it shows **armed_custom_bypass** and the `stato_grezzo` attribute. Attributes: `sessioni_aperte`, `ingressi_in_allarme`.
- `switch.elkron_mp500_connessione`: on = integration connected; off = paused so the web page/app can log in. Attributes `login_totali`, `avvii` (starts of the integration) and `login_extra`.
- `sensor.elkron_mp500_login_extra` (diagnostic): logins beyond the one each start makes; it should stay close to zero.
- `binary_sensor.elkron_mp500_memoria_allarme`: on while the panel remembers an alarm (attribute `ingressi`).
- `binary_sensor.elkron_mp500_manomissione` and `binary_sensor.elkron_mp500_guasto` (only if *Sectors access* is set in the options; no user code needed): on while the panel lists a tamper or a fault. Attributes: `voci` (device, number, name, description and panel clock of every entry), `letto_alle`, `ultimo_errore`. The lists come from the Web Server, which cannot run together with the integration's own login, so they are not polled: they are read once after start, when the inputs change in a way that can mean an alarm or a tamper (at most every 5 minutes), and with the service `elkron_mp500.read_panel_lists`. A fault that leaves the inputs untouched shows only at the next read: call the service from an automation at fixed times (for example every hour). Each read steps the integration aside for a few seconds (one extra login). The entries come from the Web Server lists and have not been checked on every panel yet.
- `event.elkron_mp500_allarme`: fires `alarm_triggered` when the alarm starts and `alarm_stopped` when it ends (attribute `ingressi`); an event is never missed, even for a short alarm.
- If the panel does not answer for more than 5 minutes (and the connection switch is on), a **Repairs** entry appears in Home Assistant.

## Weekly schedule
Replaces the panel's time programmer. Integration → Configure → *Weekly schedule*: add slots with action (arm / disarm), time, weekdays, an optional name. Arming is skipped (with a notification naming the input) if an input is open, unless the slot allows it. Disarming slots need **Allow disarming without a code from automations** in *Settings* (the keypad and `alarm_disarm` keep asking for the code). `switch.elkron_mp500_programmazione` pauses the whole schedule (holidays); each run fires the event `elkron_mp500_schedule_run`. Turn the panel's own programmer off. **Programs:** slots belong to programs ("Normale", "Vacanza"…); each program has its own switch `switch.elkron_mp500_programma_<name>` and only the programs that are on run. A ready-made dashboard view is in `dashboards/programmazione.yaml`. After an arming slot the integration checks the sectors and notifies you if one is missing; the last runs are kept in the `storico` attribute of `switch.elkron_mp500_programmazione`.  Slots are kept in Home Assistant, runs missed while it was off are not made up. **Sectors:** leave them empty for the whole system, or pick some (for example only sector 7 while on holiday) to arm/disarm just those, through the Web Server like the web page does. That needs *Sectors access* in the options (Web Server user, password and your 6-digit user code; the password is stored as a hash, the code as typed, both only in your Home Assistant). The services `elkron_mp500.arm_sectors` / `disarm_sectors` (`sectors: [7]`) do the same from automations. Each sector command releases the panel connection for a few seconds, then reconnects.

## Alert blueprints
Two ready-made automations in `blueprints/automation/elkron_mp500/`:

- **Intrusion alert** (`intrusion_alert.yaml`): starts when the alarm goes off. Each *box* is a normal action list, so you can warn as many people and devices as you like: up to four push boxes (one per person or group, e.g. `notify.mobile_app_...`), a persistent notification in Home Assistant, voice boxes for Google/Nest speakers (`tts.speak`), Alexa (`notify.alexa_media`) and Assist satellites (`assist_satellite.announce`), and an extra box for cameras, lights, scripts. Variables available in every box: `{{ titolo }}`, `{{ messaggio }}`, `{{ ingressi }}` (names of the inputs that raised the alarm), `{{ ora }}`.
- **Connection lost** (`connection_lost.yaml`): warns you when the panel has not answered for N minutes; silent while the connection switch is off.

HACS installs only the integration folder and cannot install blueprints, so import them once with these buttons:

- Intrusion alert: [![Open your Home Assistant instance and show the blueprint import dialog.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https://github.com/stefanodr/ha-elkron-mp500/blob/main/blueprints/automation/elkron_mp500/intrusion_alert.yaml)
- Connection lost: [![Open your Home Assistant instance and show the blueprint import dialog.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https://github.com/stefanodr/ha-elkron-mp500/blob/main/blueprints/automation/elkron_mp500/connection_lost.yaml)

Or by hand: Settings → Automations → Blueprints → Import blueprint, paste the file's GitHub URL (or copy the files into `config/blueprints/automation/elkron_mp500/`).

## Arming and disarming

It uses the panel's total arm/disarm TCP command. **Total arming and disarming are verified on a real MP500/8** (version 1.4.5). After each command the integration re-reads the state for about 10 seconds: if it does not change, it raises an error instead of pretending it worked. The panel does not always send a confirmation reply to the command, so the proof that it worked is the state read right afterwards. The network command does not carry a user code: to avoid unwanted disarming set the Home Assistant **disarm code** (section below) and **protect the `Sistema` entity** (Home Assistant users, automations, dashboards) as you would protect the keypad.

## Known limitations

- Tested only on an **MP500/8 with IT500WEB** (firmware `it500web 2.0.170615`): reading inputs, state, and total arm and disarm are verified on this installation. Other models, firmwares or installations are unverified.
- **Plant code other than the factory one:** the plant code is also sent in the TCP session-opening frame. With the factory value the frame is identical to the captured one; with other values it follows the same layout but is **unverified** on a real panel. If it does not work, open an issue.
- **Total arming** = frame verified with all sectors (mask `ff 00`). Installations with more than 8 sectors may behave differently.
- Input values other than `00` and `02` (for example excluded, tamper, alarm) are unknown: look at `raw_state` and report them.
- In my tests two inputs (a double door and a wireless PIR) did not change in the bytes read: the mapping of some wireless sensors to inputs may not be direct.
- The panel accepts one web login at a time: for the web page, the Android app or Hi-Connect turn off the `Connessione centrale` switch first (it resumes by itself after 15 minutes).
- The panel accepts one web login at a time: for the web page, the Android app or Hi-Connect turn off the `Connessione centrale` switch first (it resumes by itself after 15 minutes).
- The protocol is undocumented: a module firmware update may change it.

## Security

- The Web Server user and password are **not stored**.
- Plant code and technical code are stored in the Home Assistant configuration (needed at every reconnection). The factory codes are well known: change them on the panel if you can.
- Never paste passwords or codes into issues, logs or public network captures.

## Troubleshooting

| Symptom | What to check |
|---|---|
| "Connection refused" | IP and port; the module's TCP service; retry in a few seconds. |
| "Cannot communicate" | Network, IP, firewall; Web Server busy with another client. |
| "The panel did not accept the plant code or technical code" | Typed correctly? Did you change them on the panel? |
| "Invalid Web Server user or password" | Same credentials as the module's web page. |
| Sensors always "unavailable" | Home Assistant log (`custom_components.elkron_mp500`); `sessioni_aperte`. |
| Web page / app cannot log in ("authentication failed") | Turn off `switch.elkron_mp500_connessione`: the panel holds one web login at a time. |
| After a hard kill of Home Assistant (container killed, power cut) the integration waits and retries | The panel keeps the old web session for about 2 minutes (`maxidle` 120). Since 1.9.0 the integration closes it at the next start using the cookie it saved; if that fails it retries by itself (10, 20, 40, 80 s): no action needed. A normal stop or restart logs out cleanly. |
| Arming: "State after the command not confirmed" | The panel did not change state (e.g. open inputs blocking arming): check on the panel. |

For a detailed log add to `configuration.yaml`:
```yaml
logger:
  logs:
    custom_components.elkron_mp500: debug
```

## Reporting a problem or contributing

Open an issue with: model and firmware version (the `cmodel` and `backend` fields of the module's `/sys/info.cgi` page), Home Assistant version, and the log (without passwords or codes). Network captures (Wireshark) are very useful but **contain credentials**: redact them before sharing.

## Development and tests

The tests use a simulated panel and need no hardware:
```
python -I tests/test_fake_panel.py      # protocol (uses the panel's network ports, on localhost)
python - < tests/test_ha_parts.py       # Home Assistant side (needs the homeassistant package)
```
See `CHANGELOG.md` for the version history. MIT licence.
