"""SmartRow workout controls."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_ADDRESS
from .smartrow_session import SmartRowSession, smartrow_device_info

DESCRIPTION = ButtonEntityDescription(
    key="stop_session", name="Stop and reset workout", icon="mdi:stop-circle-outline"
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up SmartRow's explicit stop/reset control."""
    async_add_entities([SmartRowStopSessionButton(entry.runtime_data, entry)])


class SmartRowStopSessionButton(ButtonEntity):
    """Send the observed SmartRow stop/reset command."""

    entity_description = DESCRIPTION

    def __init__(self, session: SmartRowSession, entry: ConfigEntry) -> None:
        self._session = session
        self._attr_unique_id = f"{entry.data[CONF_ADDRESS]}_{DESCRIPTION.key}"
        self._attr_device_info = smartrow_device_info(entry)

    async def async_press(self) -> None:
        """Stop and reset the active workout on the next BLE interval."""
        self._session.async_stop_session()
