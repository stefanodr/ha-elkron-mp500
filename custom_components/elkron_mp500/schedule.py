"""Weekly arm/disarm schedule, run by the integration (like the panel's programmer).

The slots live in a Home Assistant Store (editing them does not reload the
integration, which would cost a login on the panel). Each slot: days, time,
action (arm / disarm) and sectors.

Sectors: a slot with no sectors arms/disarms everything over the TCP channel.
A slot with sectors uses the Web Server (see ``sectors.py``), which needs the
web user, password and code in the options.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store

from .const import CONF_ALLOW_SCHEDULED_DISARM, DOMAIN, input_entity_id

_LOGGER = logging.getLogger(__name__)

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ACTION_ARM = "arm"
ACTION_DISARM = "disarm"
ACTIONS = (ACTION_ARM, ACTION_DISARM)
EVENT_SCHEDULE_RUN = f"{DOMAIN}_schedule_run"
MAX_SLOTS = 40

# result of a run (event field "result")
DONE = "done"
SKIPPED_STATE = "skipped_already"  # already in the wanted state
SKIPPED_OPEN = "skipped_open_input"
SKIPPED_OFF = "skipped_schedule_off"
SKIPPED_NO_CODE_OPTION = "refused_disarm_not_allowed"
FAILED = "failed"


def valid_time(value: Any) -> str | None:
    """Return "HH:MM" for "H:MM", "HH:MM" or "HH:MM:SS", else None."""
    try:
        parts = str(value).split(":")
        hh, mm = int(parts[0]), int(parts[1])
    except (ValueError, IndexError):
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return f"{hh:02d}:{mm:02d}"


def normalize_slot(raw: dict) -> dict:
    """Build a clean slot from user input; raise ValueError with an error key."""
    time_ = valid_time(raw.get("time"))
    if time_ is None:
        raise ValueError("invalid_time")
    days = [d for d in DAYS if d in (raw.get("days") or [])]
    if not days:
        raise ValueError("no_days")
    action = raw.get("action")
    if action not in ACTIONS:
        raise ValueError("invalid_action")
    try:
        sectors = sorted({int(s) for s in (raw.get("sectors") or [])})
    except (TypeError, ValueError):
        raise ValueError("invalid_sectors") from None
    if any(n < 1 or n > 8 for n in sectors):
        raise ValueError("invalid_sectors")
    return {
        "id": raw.get("id") or uuid.uuid4().hex[:8],
        "name": (raw.get("name") or "").strip(),
        "enabled": bool(raw.get("enabled", True)),
        "action": action,
        "time": time_,
        "days": days,
        "sectors": sectors,
        "arm_if_open": bool(raw.get("arm_if_open", False)),
    }


def due_slots(slots: list[dict], now: datetime) -> list[dict]:
    """Enabled slots that fire at this minute of this weekday."""
    hhmm = now.strftime("%H:%M")
    day = DAYS[now.weekday()]
    return [s for s in slots if s.get("enabled", True) and s["time"] == hhmm and day in s["days"]]


def describe(slot: dict) -> str:
    label = "Inserisci" if slot["action"] == ACTION_ARM else "Disinserisci"
    days = ",".join(slot["days"]) if len(slot["days"]) < 7 else "ogni giorno"
    state = "" if slot.get("enabled", True) else " [disattivata]"
    name = f" «{slot['name']}»" if slot.get("name") else ""
    sect = f" settori {','.join(str(n) for n in slot['sectors'])}" if slot.get("sectors") else ""
    return f"{slot['time']} {label}{sect} ({days}){name}{state}"


class ElkronScheduler:
    """Loads the slots and runs them each minute."""

    def __init__(self, hass: HomeAssistant, entry, coordinator, client, sector_control=None) -> None:
        self.hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._client = client
        self._sector_control = sector_control
        self._store = Store(hass, 1, f"{DOMAIN}_schedule_{entry.entry_id}")
        self.slots: list[dict] = []
        self.enabled = True
        self.last_run: dict | None = None
        self._unsub = None
        self._listeners: list = []

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.enabled = bool(data.get("enabled", True))
        self.slots = []
        for raw in data.get("slots", []):
            try:
                self.slots.append(normalize_slot(raw))
            except (ValueError, TypeError):
                _LOGGER.warning("Fascia di programmazione ignorata (non valida): %s", raw)

    def _data(self) -> dict:
        return {"enabled": self.enabled, "slots": self.slots}

    async def async_save(self) -> None:
        await self._store.async_save(self._data())
        self._notify()

    @callback
    def async_start(self) -> None:
        self._unsub = async_track_time_change(self.hass, self._tick, second=0)

    @callback
    def async_stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

    # ---- entities listen for changes ------------------------------------
    @callback
    def add_listener(self, cb):
        self._listeners.append(cb)

        def _remove():
            if cb in self._listeners:
                self._listeners.remove(cb)

        return _remove

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    # ---- editing --------------------------------------------------------
    async def async_upsert(self, raw: dict) -> dict:
        slot = normalize_slot(raw)
        for i, s in enumerate(self.slots):
            if s["id"] == slot["id"]:
                self.slots[i] = slot
                break
        else:
            if len(self.slots) >= MAX_SLOTS:
                raise ValueError("too_many_slots")
            self.slots.append(slot)
        self.slots.sort(key=lambda s: s["time"])
        await self.async_save()
        return slot

    async def async_delete(self, slot_id: str) -> None:
        self.slots = [s for s in self.slots if s["id"] != slot_id]
        await self.async_save()

    async def async_set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        await self.async_save()

    def next_run(self, now: datetime) -> tuple[datetime, dict] | None:
        """Next enabled slot after ``now`` (looks one week ahead)."""
        from datetime import timedelta

        best = None
        for add in range(0, 8):
            day = now + timedelta(days=add)
            for s in self.slots:
                if not s.get("enabled", True) or DAYS[day.weekday()] not in s["days"]:
                    continue
                hh, mm = (int(x) for x in s["time"].split(":"))
                at = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if at > now and (best is None or at < best[0]):
                    best = (at, s)
            if best:
                break
        return best

    # ---- running --------------------------------------------------------
    async def _tick(self, now: datetime) -> None:
        due = due_slots(self.slots, now)
        if not due:
            return
        # Several slots in the same minute: run them in time order, one at a time.
        for slot in due:
            self.hass.async_create_task(self.async_run(slot))

    def _open_inputs(self, sectors: list[int] | None = None) -> list[str]:
        data = self._coordinator.data or {}
        sensors = (self._entry.options.get("structure") or {}).get("sensors") or {}
        names = []
        for i, state in enumerate(data.get("inputs", []), start=1):
            if sectors and str(i) in sensors and not set(sensors[str(i)].get("sectors", [])) & set(sectors):
                continue  # this input belongs to other sectors
            if state & 0x02:
                st = self.hass.states.get(input_entity_id(i))
                names.append((st.name if st else None) or f"Ingresso {i}")
        return names

    def _is_armed(self) -> bool | None:
        data = self._coordinator.data or {}
        raw = data.get("global_state")
        if not raw:
            return None
        return bytes(raw[:2]) != b"\x00\x00"

    async def async_run(self, slot: dict) -> str:
        result, detail = await self._execute(slot)
        self.last_run = {
            "slot": describe(slot),
            "result": result,
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        self.hass.bus.async_fire(
            EVENT_SCHEDULE_RUN,
            {
                "slot_id": slot["id"],
                "name": slot.get("name", ""),
                "action": slot["action"],
                "result": result,
                "open_inputs": detail,
            },
        )
        if result in (FAILED, SKIPPED_OPEN, SKIPPED_NO_CODE_OPTION):
            from homeassistant.components import persistent_notification

            text = {
                FAILED: "Comando non riuscito: " + str(detail),
                SKIPPED_OPEN: "Allarme NON inserito, ingresso aperto: " + ", ".join(detail or []),
                SKIPPED_NO_CODE_OPTION: (
                    "Disinserimento programmato non eseguito: attiva nelle opzioni "
                    "\"Consenti il disinserimento senza codice alle automazioni\"."
                ),
            }[result]
            persistent_notification.async_create(
                self.hass,
                f"{describe(slot)}\n{text}",
                title="Elkron MP500 - programmazione",
                notification_id=f"{DOMAIN}_schedule_{slot['id']}",
            )
        self._notify()
        return result

    async def _execute_sectors(self, slot: dict):
        sc = self._sector_control
        if sc is None or not sc.configured:
            return FAILED, "accesso utente al Web Server non configurato (opzioni → Settori)"
        sectors = slot["sectors"]
        if slot["action"] == ACTION_ARM:
            open_inputs = self._open_inputs(sectors)
            if open_inputs and not slot.get("arm_if_open"):
                return SKIPPED_OPEN, open_inputs
        elif not self._entry.options.get(CONF_ALLOW_SCHEDULED_DISARM, False):
            return SKIPPED_NO_CODE_OPTION, None
        _, executed = await sc.async_command(slot["action"], sectors)
        await self._coordinator.async_request_refresh()
        return (DONE if executed else SKIPPED_STATE), None

    async def _execute(self, slot: dict):
        if not self.enabled:
            return SKIPPED_OFF, None
        armed = self._is_armed()
        try:
            if slot.get("sectors"):
                return await self._execute_sectors(slot)
            if slot["action"] == ACTION_ARM:
                if armed is False or armed is None:
                    open_inputs = self._open_inputs()
                    if open_inputs and not slot.get("arm_if_open"):
                        return SKIPPED_OPEN, open_inputs
                    await self._client.arm()
                    await self._coordinator.async_request_refresh()
                    return DONE, None
                return SKIPPED_STATE, None
            # disarm
            if not self._entry.options.get(CONF_ALLOW_SCHEDULED_DISARM, False):
                return SKIPPED_NO_CODE_OPTION, None
            if armed is False:
                return SKIPPED_STATE, None
            _LOGGER.info("Disinserimento programmato (%s)", describe(slot))
            await self._client.disarm()
            await self._coordinator.async_request_refresh()
            return DONE, None
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Programmazione %s non riuscita: %s", describe(slot), err, exc_info=True)
            return FAILED, str(err)
