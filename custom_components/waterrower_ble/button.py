"""SmartRow workout controls."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_ADDRESS
from .smartrow_session import SmartRowSession, smartrow_device_info

STOP_SESSION = ButtonEntityDescription(
    key="stop_session", name="Stop and reset workout", icon="mdi:stop-circle-outline"
)
RECONNECT = ButtonEntityDescription(
    key="reconnect", name="Reconnect", icon="mdi:bluetooth-connect"
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the SmartRow controls."""
    session: SmartRowSession = entry.runtime_data
    async_add_entities(
        [
            SmartRowStopSessionButton(session, entry, STOP_SESSION),
            SmartRowReconnectButton(session, entry, RECONNECT),
        ]
    )


class SmartRowButton(ButtonEntity):
    """Base for buttons that control the shared SmartRow session."""

    def __init__(
        self,
        session: SmartRowSession,
        entry: ConfigEntry,
        description: ButtonEntityDescription,
    ) -> None:
        self.entity_description = description
        self._session = session
        self._attr_unique_id = f"{entry.data[CONF_ADDRESS]}_{description.key}"
        self._attr_device_info = smartrow_device_info(entry)


class SmartRowStopSessionButton(SmartRowButton):
    """Send the observed SmartRow stop/reset command."""

    async def async_press(self) -> None:
        """Stop and reset the active workout."""
        self._session.async_stop_session()


class SmartRowReconnectButton(SmartRowButton):
    """Start over with a new connection."""

    async def async_press(self) -> None:
        """Drop any connection and look for SmartRow right away."""
        self._session.async_reconnect()
