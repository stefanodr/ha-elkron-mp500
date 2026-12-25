from __future__ import annotations

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, ENTITY_PREFIX

LOGIN_EXTRA_ENTITY_ID = f"sensor.{ENTITY_PREFIX}_login_extra"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([ElkronLoginExtraSensor(data["coordinator"], data["logins"], entry)])


class ElkronLoginExtraSensor(CoordinatorEntity, SensorEntity):
    """Logins on the panel beyond the one each start of the integration makes.

    Restarts of Home Assistant and reloads of the integration are not counted: this
    number should stay close to zero. A value that keeps growing means the session
    is being dropped and reopened.
    """

    _attr_should_poll = False
    _attr_icon = "mdi:login-variant"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, logins, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._logins = logins
        self._attr_unique_id = f"{entry.entry_id}_login_extra"
        self.entity_id = LOGIN_EXTRA_ENTITY_ID
        self._attr_name = "Login extra"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}}

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> int:
        return self._logins.extra

    @property
    def extra_state_attributes(self):
        return {
            "login_totali": self._logins.count,
            "avvii": self._logins.starts,
            "sessioni_web": self._logins.web,
            "contatore_dal": self._logins.since,
        }
