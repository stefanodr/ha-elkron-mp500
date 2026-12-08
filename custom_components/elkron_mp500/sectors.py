"""Arm / disarm single sectors through the Web Server (user session).

The TCP channel the integration uses only knows "everything". Sectors are
changed by the web page with ``activate.cgi`` / ``deactivate.cgi`` after the
user code (see ``protocol.web_sectors``). That needs a web user, its password
(stored only as the md5(md5()) hash the page itself sends) and the user code
(sent in clear by the panel's own protocol, so stored as typed). They are kept in
the config entry options and used only for sector commands.

Each command is one short session: the integration's own login is released,
the command is made, and the integration reconnects.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from .const import CONF_SECTOR_CODE, CONF_SECTOR_PWD_HASH, CONF_SECTOR_USER
from .alarm import armed_sectors
from .protocol import web_sectors

_LOGGER = logging.getLogger(__name__)

SECTOR_RANGE = range(1, 9)


class SectorAccessMissing(ValueError):
    """Web user, password or code not set in the options."""


def clean_zones(zones) -> list[int]:
    out = sorted({int(z) for z in (zones or [])})
    if not out or any(z not in SECTOR_RANGE for z in out):
        raise ValueError("invalid_sectors")
    return out


class SectorControl:
    def __init__(self, hass, entry, client, coordinator=None) -> None:
        self.hass = hass
        self._entry = entry
        self._client = client
        self._coordinator = coordinator
        self._lock = asyncio.Lock()
        self.last_zones: list[int] | None = None
        self.last_zones_at: str | None = None

    @property
    def configured(self) -> bool:
        o = self._entry.options
        return bool(o.get(CONF_SECTOR_USER) and o.get(CONF_SECTOR_PWD_HASH) and o.get(CONF_SECTOR_CODE))

    def _remember(self, zones: list[int] | None) -> None:
        if zones is None:
            return  # the panel did not give the sectors: keep what was known
        self.last_zones = zones
        self.last_zones_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _known_armed(self) -> list[int] | None:
        """Armed sectors from the panel state the integration polls, if it is fresh."""
        c = self._coordinator
        if c is None or not getattr(c, "last_update_success", False):
            return None
        raw = (c.data or {}).get("global_state")
        if not raw or getattr(self._client, "paused", False):
            return None
        return armed_sectors(raw)

    async def async_read(self) -> list[int] | None:
        """Armed sectors (read only; no command is sent)."""
        o = self._entry.options
        if not self.configured:
            raise SectorAccessMissing("Accesso utente al Web Server non configurato")
        async with self._lock:
            zones, _ = await self._client.run_web_session(
                lambda: web_sectors(
                    self._client.host, o[CONF_SECTOR_USER], o[CONF_SECTOR_PWD_HASH], o[CONF_SECTOR_CODE]
                )
            )
        self._remember(zones)
        return zones

    async def async_command(self, action: str, zones) -> tuple[list[int] | None, bool]:
        """``action`` is "arm" or "disarm". Returns (armed sectors, command sent)."""
        wanted = clean_zones(zones)
        if not self.configured:
            raise SectorAccessMissing("Accesso utente al Web Server non configurato")
        known = self._known_armed()
        if known is not None:
            done = set(wanted) <= set(known) if action == "arm" else not (set(wanted) & set(known))
            if done:
                _LOGGER.info("Settori %s già %s: nessun comando", wanted, "inseriti" if action == "arm" else "disinseriti")
                return known, False
        o = self._entry.options
        verb = "activate" if action == "arm" else "deactivate"
        async with self._lock:
            result, executed = await self._client.run_web_session(
                lambda: web_sectors(
                    self._client.host,
                    o[CONF_SECTOR_USER],
                    o[CONF_SECTOR_PWD_HASH],
                    o[CONF_SECTOR_CODE],
                    verb,
                    wanted,
                )
            )
        self._remember(result)
        _LOGGER.info("Settori %s %s -> inseriti: %s", action, wanted, result)
        return result, executed
