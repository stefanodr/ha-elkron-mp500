"""Weekly arm/disarm schedule, run by the integration (like the panel's programmer).

The slots live in a Home Assistant Store (editing them does not reload the
integration, which would cost a login on the panel). Each slot: days, time,
action (arm / disarm) and sectors.

Sectors: a slot with no sectors arms/disarms everything over the TCP channel.
A slot with sectors uses the Web Server (see ``sectors.py``), which needs the
web user, password and code in the options.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import slugify

from .alarm import armed_sectors
from .const import CONF_ALLOW_SCHEDULED_DISARM, CONF_STRUCTURE, DOMAIN, SECTOR_COUNT, input_entity_id

_LOGGER = logging.getLogger(__name__)

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ACTION_ARM = "arm"
ACTION_DISARM = "disarm"
ACTIONS = (ACTION_ARM, ACTION_DISARM)
EVENT_SCHEDULE_RUN = f"{DOMAIN}_schedule_run"
MAX_SLOTS = 40
MAX_PROGRAMS = 12
DEFAULT_PROGRAM_ID = "normale"
DEFAULT_PROGRAM_NAME = "Normale"
MAX_HISTORY = 30
VERIFY_DELAY = 10.0  # seconds after an arm command before the sectors are checked

# result of a run (event field "result")
DONE = "done"
SKIPPED_STATE = "skipped_already"  # already in the wanted state
SKIPPED_OPEN = "skipped_open_input"
SKIPPED_OFF = "skipped_schedule_off"
SKIPPED_PROGRAM_OFF = "skipped_program_off"
ARMED_INCOMPLETE = "armed_incomplete"  # armed, but some sectors are not armed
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
        "program": raw.get("program") or DEFAULT_PROGRAM_ID,
    }


def due_slots(slots: list[dict], now: datetime, active_programs=None) -> list[dict]:
    """Enabled slots that fire at this minute of this weekday.

    ``active_programs``: ids of the programs that are on (None = do not filter).
    """
    hhmm = now.strftime("%H:%M")
    day = DAYS[now.weekday()]
    return [
        s
        for s in slots
        if s.get("enabled", True)
        and s["time"] == hhmm
        and day in s["days"]
        and (active_programs is None or s.get("program", DEFAULT_PROGRAM_ID) in active_programs)
    ]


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
        self.programs: list[dict] = [self._default_program()]
        self.on_program_added = None  # set by the switch platform
        self.enabled = True
        self.last_run: dict | None = None
        self.history: list[dict] = []  # last runs, kept across restarts
        self._unsub = None
        self._listeners: list = []

    @staticmethod
    def _default_program() -> dict:
        return {"id": DEFAULT_PROGRAM_ID, "name": DEFAULT_PROGRAM_NAME, "enabled": True}

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.enabled = bool(data.get("enabled", True))
        # Stores written before programs existed have none: the slots go to "Normale".
        self.programs = []
        for raw in data.get("programs", []):
            if isinstance(raw, dict) and raw.get("id") and raw.get("name"):
                self.programs.append(
                    {"id": str(raw["id"]), "name": str(raw["name"]), "enabled": bool(raw.get("enabled", True))}
                )
        if not self.programs:
            self.programs = [self._default_program()]
        self.history = [h for h in data.get("history", []) if isinstance(h, dict)][-MAX_HISTORY:]
        self.last_run = self.history[-1] if self.history else None
        self.slots = []
        for raw in data.get("slots", []):
            try:
                self.slots.append(normalize_slot(raw))
            except (ValueError, TypeError):
                _LOGGER.warning("Fascia di programmazione ignorata (non valida): %s", raw)
        known = {p["id"] for p in self.programs}
        for slot in self.slots:
            if slot["program"] not in known:  # program lost: do not drop the slot
                slot["program"] = self.programs[0]["id"]

    def _data(self) -> dict:
        return {
            "enabled": self.enabled,
            "programs": self.programs,
            "slots": self.slots,
            "history": self.history,
        }

    # ---- programs -------------------------------------------------------
    def get_program(self, program_id: str) -> dict | None:
        return next((p for p in self.programs if p["id"] == program_id), None)

    def program_enabled(self, program_id: str) -> bool:
        p = self.get_program(program_id)
        return bool(p and p["enabled"])

    def active_program_ids(self) -> set[str]:
        return {p["id"] for p in self.programs if p["enabled"]}

    def slots_of(self, program_id: str) -> list[dict]:
        return [s for s in self.slots if s["program"] == program_id]

    async def async_add_program(self, name: str) -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("invalid_program_name")
        if len(self.programs) >= MAX_PROGRAMS:
            raise ValueError("too_many_programs")
        if any(p["name"].casefold() == name.casefold() for p in self.programs):
            raise ValueError("program_exists")
        base = slugify(name) or "programma"
        pid, n = base, 2
        while self.get_program(pid):
            pid, n = f"{base}_{n}", n + 1
        program = {"id": pid, "name": name, "enabled": True}
        self.programs.append(program)
        await self.async_save()
        if self.on_program_added:
            self.on_program_added(program)
        return program

    async def async_rename_program(self, program_id: str, name: str) -> None:
        name = (name or "").strip()
        program = self.get_program(program_id)
        if program is None or not name:
            raise ValueError("invalid_program_name")
        if any(p["id"] != program_id and p["name"].casefold() == name.casefold() for p in self.programs):
            raise ValueError("program_exists")
        program["name"] = name
        await self.async_save()

    async def async_delete_program(self, program_id: str) -> None:
        """Delete a program and its slots (the last program cannot be deleted)."""
        if len(self.programs) <= 1 or self.get_program(program_id) is None:
            raise ValueError("last_program")
        self.programs = [p for p in self.programs if p["id"] != program_id]
        self.slots = [s for s in self.slots if s["program"] != program_id]
        await self.async_save()  # the program's switch removes itself

    async def async_set_program_enabled(self, program_id: str, enabled: bool) -> None:
        program = self.get_program(program_id)
        if program is not None:
            program["enabled"] = bool(enabled)
            await self.async_save()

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

    def next_run(self, now: datetime, program_id: str | None = None) -> tuple[datetime, dict] | None:
        """Next enabled slot after ``now`` (looks one week ahead).

        Without ``program_id`` only slots of programs that are on count.
        """
        from datetime import timedelta

        active = self.active_program_ids()
        best = None
        for add in range(0, 8):
            day = now + timedelta(days=add)
            for s in self.slots:
                if not s.get("enabled", True) or DAYS[day.weekday()] not in s["days"]:
                    continue
                if program_id is not None:
                    if s["program"] != program_id:
                        continue
                elif s["program"] not in active:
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
        due = due_slots(self.slots, now, self.active_program_ids())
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

    def _sector_count(self) -> int:
        sectors = (self._entry.options.get(CONF_STRUCTURE) or {}).get("sectors") or {}
        return max(len(sectors), 0) or SECTOR_COUNT

    async def _verify_armed(self, slot: dict) -> list[int]:
        """After an arm command: sectors that should be armed but are not."""
        await asyncio.sleep(VERIFY_DELAY)
        await self._coordinator.async_request_refresh()
        raw = (self._coordinator.data or {}).get("global_state")
        if not raw:
            return []
        wanted = set(slot.get("sectors") or range(1, self._sector_count() + 1))
        return sorted(wanted - set(armed_sectors(raw, max(self._sector_count(), 8))))

    async def async_run(self, slot: dict) -> str:
        result, detail = await self._execute(slot)
        if result == DONE and slot["action"] == ACTION_ARM:
            missing = await self._verify_armed(slot)
            if missing:
                result, detail = ARMED_INCOMPLETE, missing
        self.last_run = {
            "slot": describe(slot),
            "result": result,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self.history = (self.history + [self.last_run])[-MAX_HISTORY:]
        await self._store.async_save(self._data())
        self.hass.bus.async_fire(
            EVENT_SCHEDULE_RUN,
            {
                "slot_id": slot["id"],
                "name": slot.get("name", ""),
                "action": slot["action"],
                "result": result,
                "program": slot.get("program", DEFAULT_PROGRAM_ID),
                "open_inputs": detail if result == SKIPPED_OPEN else None,
                "missing_sectors": detail if result == ARMED_INCOMPLETE else None,
            },
        )
        if result in (FAILED, SKIPPED_OPEN, SKIPPED_NO_CODE_OPTION, ARMED_INCOMPLETE):
            from homeassistant.components import persistent_notification

            items = ", ".join(str(x) for x in (detail or [])) if isinstance(detail, list) else str(detail)
            if result == FAILED:
                text = "Comando non riuscito: " + str(detail)
            elif result == SKIPPED_OPEN:
                text = "Allarme NON inserito, ingresso aperto: " + items
            elif result == ARMED_INCOMPLETE:
                text = "Inserimento eseguito ma questi settori NON risultano inseriti: " + items
            else:
                text = (
                    "Disinserimento programmato non eseguito: attiva nelle opzioni "
                    "\"Consenti il disinserimento senza codice alle automazioni\"."
                )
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
        if not self.program_enabled(slot.get("program", DEFAULT_PROGRAM_ID)):
            return SKIPPED_PROGRAM_OFF, None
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
