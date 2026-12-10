"""Tamper, alarm memory and fault lists of the panel, read from the Web Server.

The TCP channel does not say which input has a tamper or what the panel reports
as a fault; the Web Server lists them (``getbreakings.cgi``, ``getfailures.cgi``,
see ``protocol.web_panel_lists``). A user session cannot run together with the
integration's own login, so the lists are not polled: they are read

- once, shortly after the integration has connected;
- when the input bytes change in a way that can mean an alarm or a tamper
  (bits other than open / isolated), at most once every ``COOLDOWN`` seconds;
- on request, with the service ``elkron_mp500.read_panel_lists`` (an automation
  can call it at fixed times: a fault that leaves the inputs untouched is seen
  only that way).

Needs the web user and password of the *Sectors access* options (no user code).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from .const import CONF_SECTOR_PWD_HASH, CONF_SECTOR_USER
from .protocol import web_panel_lists

_LOGGER = logging.getLogger(__name__)

STARTUP_DELAY = 45  # seconds after the first successful read
COOLDOWN = 300  # minimum seconds between two automatic reads
QUIET_BITS = 0x02 | 0x10  # open and isolated: they do not trigger a read


def input_signature(inputs) -> tuple:
    """Inputs with bits that can mean alarm or tamper (index, byte)."""
    return tuple((i, v) for i, v in enumerate(inputs or [], 1) if v & ~QUIET_BITS)


class PanelLists:
    def __init__(self, hass: HomeAssistant, entry, client, coordinator) -> None:
        self.hass = hass
        self._entry = entry
        self._client = client
        self._coordinator = coordinator
        self._lock = asyncio.Lock()
        self._unsub_coordinator: CALLBACK_TYPE | None = None
        self._unsub_timer: CALLBACK_TYPE | None = None
        self._last_signature: tuple | None = None
        self._last_auto = 0.0
        self.data: dict | None = None
        self.updated_at: str | None = None
        self.last_error: str | None = None
        self.listeners: list[CALLBACK_TYPE] = []

    @property
    def configured(self) -> bool:
        o = self._entry.options
        return bool(o.get(CONF_SECTOR_USER) and o.get(CONF_SECTOR_PWD_HASH))

    @callback
    def async_start(self) -> None:
        if not self.configured:
            return
        self._last_signature = input_signature((self._coordinator.data or {}).get("inputs"))
        self._unsub_timer = async_call_later(self.hass, STARTUP_DELAY, self._startup)
        self._unsub_coordinator = self._coordinator.async_add_listener(self._on_update)

    @callback
    def async_stop(self) -> None:
        if self._unsub_coordinator:
            self._unsub_coordinator()
            self._unsub_coordinator = None
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None

    async def _startup(self, _now) -> None:
        self._unsub_timer = None
        await self.async_refresh()

    @callback
    def _on_update(self) -> None:
        data = self._coordinator.data or {}
        if not self._coordinator.last_update_success or getattr(self._client, "paused", False):
            return
        sig = input_signature(data.get("inputs"))
        if sig == self._last_signature:
            return
        now = self.hass.loop.time()
        if now - self._last_auto < COOLDOWN:
            return  # keep the old signature: the change is read at the next update after the pause
        self._last_signature = sig
        self._last_auto = now
        self.hass.async_create_task(self.async_refresh())

    async def async_refresh(self) -> dict | None:
        """Read the lists now. Returns the data, or None if the read failed."""
        if not self.configured:
            return None
        o = self._entry.options
        async with self._lock:
            try:
                self.data = await self._client.run_web_session(
                    lambda: web_panel_lists(self._client.host, o[CONF_SECTOR_USER], o[CONF_SECTOR_PWD_HASH])
                )
                self.last_error = None
                self.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            except Exception as err:  # noqa: BLE001 - the sensors keep the last data
                self.last_error = f"{type(err).__name__}: {err}"
                _LOGGER.warning("Lettura delle liste della centrale non riuscita: %s", self.last_error)
        for listener in list(self.listeners):
            listener()
        return self.data
