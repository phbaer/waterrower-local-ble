"""Home Assistant integration for WaterRower LightRing and SmartRow."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import (
    ATTR_ADDRESS,
    ATTR_PIXELS,
    CONF_ADDRESS,
    CONF_DEVICE_TYPE,
    DEVICE_TYPE_SMARTROW,
    DOMAIN,
    SERVICE_SET_PIXELS,
)
from .protocol import LED_COUNT
from .smartrow_session import SmartRowSession

LIGHTRING_PLATFORMS: tuple[Platform, ...] = (Platform.LIGHT,)
SMARTROW_PLATFORMS: tuple[Platform, ...] = (Platform.SENSOR, Platform.BUTTON)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_COLOR_COMPONENT = vol.All(vol.Coerce(int), vol.Range(min=0, max=255))
SET_PIXELS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ADDRESS): cv.string,
        vol.Required(ATTR_PIXELS): vol.All(
            [vol.ExactSequence([_COLOR_COMPONENT] * 3)], vol.Length(max=LED_COUNT)
        ),
    }
)


def _is_smartrow(entry: ConfigEntry) -> bool:
    return entry.data.get(CONF_DEVICE_TYPE) == DEVICE_TYPE_SMARTROW


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register services shared by all configured LightRings."""

    async def async_set_pixels(call: ServiceCall) -> None:
        address = call.data[ATTR_ADDRESS].upper()
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            if not _is_smartrow(entry) and entry.data[CONF_ADDRESS].upper() == address:
                await entry.runtime_data.async_set_pixels(call.data[ATTR_PIXELS])
                return
        raise HomeAssistantError(
            f"No configured WaterRower LightRing has address {address}"
        )

    hass.services.async_register(
        DOMAIN, SERVICE_SET_PIXELS, async_set_pixels, schema=SET_PIXELS_SCHEMA
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a LightRing or SmartRow from a config entry.

    ``runtime_data`` holds the SmartRowSession, or the LightRing light entity
    that its platform stores there.
    """
    if not _is_smartrow(entry):
        await hass.config_entries.async_forward_entry_setups(entry, LIGHTRING_PLATFORMS)
        return True

    session = SmartRowSession(hass, entry)
    entry.runtime_data = session
    await hass.config_entries.async_forward_entry_setups(entry, SMARTROW_PLATFORMS)
    session.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a LightRing or SmartRow config entry."""
    if not _is_smartrow(entry):
        return await hass.config_entries.async_unload_platforms(
            entry, LIGHTRING_PLATFORMS
        )
    unloaded = await hass.config_entries.async_unload_platforms(entry, SMARTROW_PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded
