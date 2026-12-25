from __future__ import annotations

import time

import voluptuous as vol
from datetime import datetime, timedelta, timezone

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .protocol import DEFAULT_PAUSE_MINUTES

SWITCH_ENTITY_ID = "switch.elkron_mp500_connessione"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            ElkronConnectionSwitch(data["coordinator"], data["client"], data["logins"], entry),
            ElkronScheduleSwitch(data["scheduler"], entry),
        ]
    )
    scheduler = data["scheduler"]
    async_add_entities([ElkronProgramSwitch(scheduler, entry, p["id"]) for p in scheduler.programs])
    # Programs added later (options) get their switch without a reload.
    scheduler.on_program_added = lambda p: async_add_entities([ElkronProgramSwitch(scheduler, entry, p["id"])])
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service("reset_login_counter", {}, "async_reset_login_counter")
    platform.async_register_entity_service(
        "pause", {vol.Optional("minutes", default=DEFAULT_PAUSE_MINUTES): vol.All(vol.Coerce(float), vol.Range(min=1, max=120))},
        "async_pause",
    )


class ElkronConnectionSwitch(CoordinatorEntity, SwitchEntity):
    """On: the integration holds the panel's single web login.
    Off: paused, so the web page or the Android app can log in; resumes by itself."""

    _attr_should_poll = False
    _attr_icon = "mdi:lan-connect"

    def __init__(self, coordinator, client, logins, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._client = client
        self._logins = logins
        self._attr_unique_id = f"{entry.entry_id}_connection"
        self.entity_id = SWITCH_ENTITY_ID
        self._attr_name = "Connessione centrale"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}}

    @property
    def available(self) -> bool:
        # Always available: it is the way out of a pause.
        return True

    @property
    def is_on(self) -> bool:
        return not self._client.paused

    @property
    def extra_state_attributes(self):
        attrs = {
            "login_totali": self._logins.count,
            "avvii": self._logins.starts,
            "sessioni_web": self._logins.web,
            "login_extra": self._logins.extra,
            "contatore_dal": self._logins.since,
        }
        if self._client.paused:
            left = max(0.0, self._client.resume_at - time.monotonic())
            attrs["riprende_alle"] = (datetime.now(timezone.utc) + timedelta(seconds=left)).isoformat(
                timespec="seconds"
            )
        return attrs

    async def async_turn_off(self, **kwargs) -> None:
        await self._client.pause(DEFAULT_PAUSE_MINUTES)
        self.async_write_ha_state()
        self.coordinator.async_update_listeners()

    async def async_turn_on(self, **kwargs) -> None:
        self._client.resume()
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()

    async def async_reset_login_counter(self) -> None:
        """Call after restarting the panel: counts logins from zero again."""
        self._logins.reset()
        self.async_write_ha_state()

    async def async_pause(self, minutes: float = DEFAULT_PAUSE_MINUTES) -> None:
        await self._client.pause(minutes)
        self.async_write_ha_state()
        self.coordinator.async_update_listeners()


class ElkronScheduleSwitch(SwitchEntity):
    """Master switch of the weekly schedule (off = vacation / schedule paused)."""

    _attr_should_poll = False
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, scheduler, entry: ConfigEntry) -> None:
        self._scheduler = scheduler
        self._attr_unique_id = f"{entry.entry_id}_schedule"
        self.entity_id = "switch.elkron_mp500_programmazione"
        self._attr_name = "Programmazione generale"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}}

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._scheduler.add_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self._scheduler.enabled

    @property
    def extra_state_attributes(self):
        from homeassistant.util import dt as dt_util

        nxt = self._scheduler.next_run(dt_util.now())
        from .schedule import describe

        return {
            "fasce": [describe(s) for s in self._scheduler.slots],
            "prossima": (
                {"alle": nxt[0].isoformat(timespec="minutes"), "fascia": describe(nxt[1])} if nxt else None
            ),
            "ultima_esecuzione": self._scheduler.last_run,
            "storico": list(reversed(self._scheduler.history[-10:])),
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self._scheduler.async_set_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._scheduler.async_set_enabled(False)


class ElkronProgramSwitch(SwitchEntity):
    """One schedule program (for example "Normale", "Vacanza"): its slots run only while it is on."""

    _attr_should_poll = False
    _attr_icon = "mdi:calendar-check"

    def __init__(self, scheduler, entry: ConfigEntry, program_id: str) -> None:
        self._scheduler = scheduler
        self._program_id = program_id
        self._attr_unique_id = f"{entry.entry_id}_program_{program_id}"
        self.entity_id = f"switch.elkron_mp500_programma_{program_id}"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}}

    @property
    def name(self) -> str:
        program = self._scheduler.get_program(self._program_id)
        return f"Programma {program['name']}" if program else "Programma"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._scheduler.add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        if self._scheduler.get_program(self._program_id) is None:
            self.hass.async_create_task(self._remove())  # the program was deleted
        else:
            self.async_write_ha_state()

    async def _remove(self) -> None:
        entity_id = self.entity_id
        await self.async_remove(force_remove=True)
        registry = er.async_get(self.hass)
        if registry.async_get(entity_id):
            registry.async_remove(entity_id)

    @property
    def available(self) -> bool:
        return self._scheduler.get_program(self._program_id) is not None

    @property
    def is_on(self) -> bool:
        return self._scheduler.program_enabled(self._program_id)

    @property
    def extra_state_attributes(self):
        from homeassistant.util import dt as dt_util

        from .schedule import describe

        nxt = self._scheduler.next_run(dt_util.now(), self._program_id)
        return {
            "programma": self._program_id,
            "fasce": [describe(s) for s in self._scheduler.slots_of(self._program_id)],
            # Structured copy of the slots, for tables on the dashboard.
            "dettaglio": [
                {
                    "ora": s["time"],
                    "azione": s["action"],
                    "giorni": list(s["days"]),
                    "settori": list(s.get("sectors") or []),
                    "nome": s.get("name") or "",
                    "attiva": bool(s.get("enabled", True)),
                }
                for s in self._scheduler.slots_of(self._program_id)
            ],
            "prossima": (
                {"alle": nxt[0].isoformat(timespec="minutes"), "fascia": describe(nxt[1])} if nxt else None
            ),
        }

    async def async_turn_on(self, **kwargs) -> None:
        await self._scheduler.async_set_program_enabled(self._program_id, True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._scheduler.async_set_program_enabled(self._program_id, False)
