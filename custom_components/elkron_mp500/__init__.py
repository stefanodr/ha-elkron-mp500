from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_HOST,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_PLANT_ID,
    CONF_TECH_CODE,
    CONF_WEB_PASSWORD,
    CONF_WEB_USER,
    DEFAULT_PLANT_ID,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TECH_CODE,
    MIN_SCAN_INTERVAL,
    ALARM_ENTITY_ID,
    CONNECTION_LOST_AFTER,
    DOMAIN,
    ISSUE_CONNECTION_LOST,
    input_entity_id,
)
from .alarm import AlarmTracker
from .schedule import ElkronScheduler
from .panel_lists import PanelLists
from .sectors import SectorControl
from .protocol import ElkronBackoffError, ElkronBusyError, ElkronPausedError, ElkronTcpClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["binary_sensor", "alarm_control_panel", "switch", "event", "sensor"]

# How long the last valid state is shown after a failed reading before the
# entities become unavailable (a stale door state must not look current).
STALE_GRACE = 90


class LoginCounter:
    """Logins made on the panel since the user last said it was restarted.

    The panel was seen to stop answering after many logins; this number tells how
    many it can take. It survives Home Assistant restarts.

    Every start of the integration (a Home Assistant restart or a reload) makes one
    login on purpose, so starts are counted too: ``extra`` = logins beyond those,
    which should stay close to zero.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = Store(hass, 1, f"{DOMAIN}_logins_{entry_id}")
        self.count = 0
        self.starts = 0
        self.web = 0  # planned web sessions (sector commands, lists): their login is expected
        self.since = datetime.now(timezone.utc).isoformat(timespec="seconds")

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.count = int(data.get("count", 0))
        self.since = data.get("since", self.since)
        if data and "starts" not in data:
            # Counter saved before starts were counted: its logins cannot be told
            # apart from restarts, so begin a clean count.
            _LOGGER.info("Contatore login senza conteggio degli avvii: riparto da zero")
            self.count = 0
            self.since = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.starts = int(data.get("starts", 0)) if "starts" in data else 0
        self.web = int(data.get("web", 0)) if "starts" in data else 0

    def _data(self) -> dict:
        return {"count": self.count, "starts": self.starts, "web": self.web, "since": self.since}

    @property
    def extra(self) -> int:
        """Logins beyond the one each start makes and those after a planned web session."""
        return max(0, self.count - self.starts - self.web)

    def register_web_session(self) -> None:
        self.web += 1
        self._store.async_delay_save(self._data, 30)

    def register_start(self) -> None:
        self.starts += 1
        self._store.async_delay_save(self._data, 30)

    def increment(self) -> None:
        self.count += 1
        self._store.async_delay_save(self._data, 30)

    def reset(self) -> None:
        self.count = 0
        self.starts = 0
        self.web = 0
        self.since = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._store.async_delay_save(self._data, 1)


class ElkronCoordinator(DataUpdateCoordinator[dict]):
    """Coordinate the single TCP poll used by all Elkron entities."""

    def __init__(self, hass: HomeAssistant, client: ElkronTcpClient, interval: int) -> None:
        self.client = client
        self._last_valid_data: dict | None = None
        self._last_ok = 0.0
        self._first_failure: float | None = None
        self._tracker = AlarmTracker()
        super().__init__(
            hass,
            _LOGGER,
            name="Elkron MP500",
            update_interval=timedelta(seconds=interval),
        )

    @callback
    def _update_connection_issue(self, ok: bool, paused: bool = False) -> None:
        """Raise a Repairs issue when the panel has not answered for a while."""
        if ok or paused:
            # A pause is on purpose: it is not a fault.
            self._first_failure = None
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_CONNECTION_LOST)
            return
        now = time.monotonic()
        if self._first_failure is None:
            self._first_failure = now
        elif now - self._first_failure >= CONNECTION_LOST_AFTER:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_CONNECTION_LOST,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=ISSUE_CONNECTION_LOST,
            )

    async def _async_update_data(self) -> dict:
        try:
            data = await self.client.read_state()
            data.update(self._tracker.update(data["inputs"], data["global_state"]))
            self._last_valid_data = data
            self._last_ok = time.monotonic()
            self._update_connection_issue(True)
            return data
        except ElkronPausedError as err:
            self._update_connection_issue(False, paused=True)
            if getattr(self.client, "auto_pause", False) and self._last_valid_data is not None:
                # The integration itself stepped aside for a few seconds (sector
                # command through the Web Server): keep the last state.
                _LOGGER.debug("Lettura rimandata: pausa automatica per un comando web")
                return self._last_valid_data
            # On purpose (switch): show the entities as unavailable, not as stale.
            raise UpdateFailed(str(err)) from err
        except Exception as err:
            self._update_connection_issue(False)
            quiet = isinstance(err, (ElkronBackoffError, ElkronBusyError))
            fresh = time.monotonic() - self._last_ok < STALE_GRACE
            if self._last_valid_data is not None and fresh:
                # Short interruption: keep the last state for a while.
                if quiet:
                    _LOGGER.debug("Lettura rimandata: %s", err)
                else:
                    _LOGGER.warning(
                        "Lettura IT500WEB non riuscita; mantengo per poco l'ultimo stato valido. "
                        "Errore: %s",
                        err,
                    )
                return self._last_valid_data
            if quiet:
                _LOGGER.debug("Lettura non possibile: %s", err)
            raise UpdateFailed(f"Comunicazione IT500WEB: {err}") from err


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate entries from earlier versions of the integration.

    Version 5: the web user and password are no longer stored (they are only
    needed once, to read the names), and the plant/technical codes are saved.
    Version 6: entities created by older versions are moved once to the stable
    entity ids; after that, a rename made by the user is kept.
    """
    if entry.version < 5:
        data = {k: v for k, v in entry.data.items() if k not in (CONF_WEB_USER, CONF_WEB_PASSWORD)}
        data.setdefault(CONF_PORT, DEFAULT_PORT)
        data.setdefault(CONF_PLANT_ID, DEFAULT_PLANT_ID)
        data.setdefault(CONF_TECH_CODE, DEFAULT_TECH_CODE)
        hass.config_entries.async_update_entry(entry, data=data, version=5)
    if entry.version < 6:
        async_fix_entity_ids(er.async_get(hass), entry)
        hass.config_entries.async_update_entry(entry, version=6)
    return True


def _desired_entity_id(unique_id: str, entry_id: str) -> str | None:
    if unique_id == f"{entry_id}_alarm":
        return ALARM_ENTITY_ID
    prefix = f"{entry_id}_input_"
    if unique_id.startswith(prefix) and unique_id[len(prefix):].isdigit():
        return input_entity_id(int(unique_id[len(prefix):]))
    return None


@callback
def async_fix_entity_ids(registry: er.EntityRegistry, entry: ConfigEntry) -> None:
    """One-time move of entities created by earlier versions to the stable ids.

    Earlier versions derived the id from the name ("binary_sensor.ingresso_1_...").
    An id that is already taken is left alone.
    """
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        wanted = _desired_entity_id(item.unique_id, entry.entry_id)
        if wanted and item.entity_id != wanted and registry.async_get(wanted) is None:
            _LOGGER.info("Entità %s rinominata in %s", item.entity_id, wanted)
            registry.async_update_entity(item.entity_id, new_entity_id=wanted)


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = ElkronTcpClient(
        entry.data[CONF_HOST],
        int(entry.data.get(CONF_PORT, DEFAULT_PORT)),
        plant_id=entry.data.get(CONF_PLANT_ID, DEFAULT_PLANT_ID),
        tech_code=entry.data.get(CONF_TECH_CODE, DEFAULT_TECH_CODE),
    )
    # Each reading is a complete session on the panel: never poll faster than
    # the minimum, whatever an older configuration says.
    interval = max(
        MIN_SCAN_INTERVAL,
        int(
            entry.options.get(
                CONF_SCAN_INTERVAL,
                entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            )
        ),
    )
    coordinator = ElkronCoordinator(hass, client, interval)
    counter = LoginCounter(hass, entry.entry_id)
    await counter.async_load()
    counter.register_start()
    client.on_login = counter.increment
    client.on_web_session = counter.register_web_session

    # A hard kill leaves our web login open on the panel for about 2 minutes, and the
    # next login would be refused: the cookie is kept so that session can be closed.
    session_store = Store(hass, 1, f"{DOMAIN}_session_{entry.entry_id}")
    stale = (await session_store.async_load() or {}).get("trackid")
    if stale:
        await client.release_stale_session(stale)
        await session_store.async_save({"trackid": None})

    def _remember_session(value) -> None:
        hass.async_create_task(session_store.async_save({"trackid": value}))

    client.on_trackid = _remember_session

    try:
        await coordinator.async_config_entry_first_refresh()
    except BaseException:
        # Also when the setup is cancelled (restart while connecting): never leave
        # a login open on the panel, it would keep everybody out for about 2 minutes.
        closing = asyncio.ensure_future(client.close())
        try:
            await asyncio.shield(closing)
        except asyncio.CancelledError:
            pass
        raise

    async def _close_on_stop(_event) -> None:
        await client.close()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _close_on_stop))

    sector_control = SectorControl(hass, entry, client, coordinator)
    scheduler = ElkronScheduler(hass, entry, coordinator, client, sector_control)
    await scheduler.async_load()
    scheduler.async_start()
    entry.async_on_unload(scheduler.async_stop)
    panel_lists = PanelLists(hass, entry, client, coordinator)
    panel_lists.async_start()
    entry.async_on_unload(panel_lists.async_stop)

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "client": client,
        "coordinator": coordinator,
        "logins": counter,
        "scheduler": scheduler,
        "sectors": sector_control,
        "panel_lists": panel_lists,
    }
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        data = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        ir.async_delete_issue(hass, DOMAIN, ISSUE_CONNECTION_LOST)
        if data is not None:
            await data["client"].close()
    return unload_ok
