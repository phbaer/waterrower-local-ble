"""Light platform for WaterRower LightRing."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    EFFECT_OFF,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CONF_ADDRESS,
    CONF_DEVICE_TYPE,
    CONF_FULL_SCALE_POWER,
    CONTROL_CHARACTERISTIC_UUID,
    DEVICE_NAME,
    DEVICE_TYPE_SMARTROW,
    DOMAIN,
    MANUFACTURER,
    MODEL,
)
from .effects import NATIVE_FRAME_ID, STILL_ANIMATION_ID, build_effect, effect_names, scaled_color
from .protocol import (
    pixel_frame_command,
    solid_color_command,
    start_frame_command,
    still_image_commands,
    timeline_commands,
)
from .rowing_effects import (
    DEFAULT_FULL_SCALE_POWER_WATTS,
    MIN_UPDATE_SECONDS,
    RowingData,
    build_rowing_effect,
    rowing_effect_names,
)
from .smartrow_session import SmartRowSession

_LOGGER = logging.getLogger(__name__)

ROWING_REFRESH_SECONDS = 0.2
ROWING_RETRY_SECONDS = 10
# Frees the ring and its Bluetooth proxy slot once the SmartRow is gone.
ROWING_IDLE_DISCONNECT_SECONDS = 15


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up LightRing entities."""
    entity = WaterRowerLightRing(hass, entry)
    entry.runtime_data = entity
    async_add_entities([entity])


def _changed(
    commands: tuple[bytes, ...], sent: tuple[bytes, ...] | None
) -> tuple[bytes, ...]:
    """Return the uploads the ring does not hold yet, then the start command."""
    if sent is None:
        return commands
    *uploads, start = commands
    return (*(upload for upload in uploads if upload not in sent), start)


class WaterRowerLightRing(LightEntity):
    """An RGB light backed by one WaterRower LightRing."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_effect_list = [*effect_names(), *rowing_effect_names()]

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the LightRing entity."""
        self._hass = hass
        self._entry = entry
        self._address: str = entry.data[CONF_ADDRESS]
        self._attr_unique_id = self._address
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, self._address)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=DEVICE_NAME,
        )
        self._is_on = False
        self._rgb_color: tuple[int, int, int] | None = None
        self._brightness: int | None = None
        self._effect = EFFECT_OFF
        # Serialises user commands, including starting and stopping live effects.
        self._command_lock = asyncio.Lock()
        self._rowing_task: asyncio.Task[None] | None = None

    async def async_will_remove_from_hass(self) -> None:
        """Release the ring when the entity is removed."""
        async with self._command_lock:
            await self._async_stop_rowing_effect()

    @property
    def effect(self) -> str:
        """Return the active device-side effect."""
        return self._effect

    @property
    def is_on(self) -> bool:
        """Return whether the entity's last requested state is on."""
        return self._is_on

    @property
    def color_mode(self) -> ColorMode:
        """Return the current color mode."""
        return ColorMode.RGB

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        """Return the last requested RGB value."""
        return self._rgb_color

    @property
    def brightness(self) -> int | None:
        """Return the last requested brightness."""
        return self._brightness

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the LightRing with a solid colour or a device-side effect."""
        rgb_color = kwargs.get(ATTR_RGB_COLOR, self._rgb_color or (255, 255, 255))
        brightness = kwargs.get(
            ATTR_BRIGHTNESS,
            self._brightness if self._brightness is not None else 255,
        )
        # Dimming a live effect mid-workout must not replace it with a colour.
        keep_effect = (
            self._effect in rowing_effect_names() and ATTR_RGB_COLOR not in kwargs
        )
        effect = kwargs.get(ATTR_EFFECT, self._effect if keep_effect else EFFECT_OFF)
        async with self._command_lock:
            if effect in rowing_effect_names():
                await self._async_start_rowing_effect(effect, brightness)
            else:
                await self._async_stop_rowing_effect()
                if effect == EFFECT_OFF:
                    await self._async_write_color(*scaled_color(rgb_color, brightness))
                else:
                    await self._async_write_effect(effect, rgb_color, brightness)
            self._rgb_color = rgb_color
            self._brightness = brightness
            self._effect = effect
            self._is_on = True
            self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the LightRing."""
        async with self._command_lock:
            await self._async_stop_rowing_effect()
            await self._async_write_color(0, 0, 0)
            self._is_on = False
            self._effect = EFFECT_OFF
            self.async_write_ha_state()

    def _get_smartrow_session(self) -> SmartRowSession | None:
        """Return the loaded SmartRow session; setup allows only one."""
        for entry in self._hass.config_entries.async_loaded_entries(DOMAIN):
            if entry.data.get(CONF_DEVICE_TYPE) == DEVICE_TYPE_SMARTROW:
                return entry.runtime_data
        return None

    def _build_rowing_commands(
        self, effect: str, data: RowingData, brightness: int
    ) -> tuple[bytes, ...]:
        """Build an effect; reading the option here applies changes live."""
        return build_rowing_effect(
            effect,
            data,
            brightness,
            self._entry.options.get(
                CONF_FULL_SCALE_POWER, DEFAULT_FULL_SCALE_POWER_WATTS
            ),
        )

    async def _async_start_rowing_effect(self, effect: str, brightness: int) -> None:
        """Show a live effect now and keep it updated in the background."""
        session = self._get_smartrow_session()
        if session is None:
            raise HomeAssistantError(f"The {effect} effect needs a configured SmartRow")
        await self._async_stop_rowing_effect()
        data = session.rowing_data
        commands = self._build_rowing_commands(effect, data, brightness)
        await self._async_write_commands(*commands)
        self._rowing_task = self._hass.async_create_background_task(
            self._async_run_rowing_effect(effect, brightness, commands, data.active),
            "LightRing rowing effect",
        )

    async def _async_stop_rowing_effect(self) -> None:
        """Stop live updates and wait until their connection is released."""
        if self._rowing_task is None:
            return
        self._rowing_task.cancel()
        await asyncio.wait([self._rowing_task])
        self._rowing_task = None
        # Stay truthful if the command that replaces the effect fails.
        self._effect = EFFECT_OFF
        self.async_write_ha_state()

    async def _async_run_rowing_effect(
        self,
        effect: str,
        brightness: int,
        sent: tuple[bytes, ...] | None,
        sent_active: bool,
    ) -> None:
        """Send the effect whenever its appearance changes, until cancelled."""
        client: BleakClientWithServiceCache | None = None
        last_write = self._hass.loop.time()
        try:
            while True:
                await asyncio.sleep(ROWING_REFRESH_SECONDS)
                # Looked up every time because the SmartRow entry may reload.
                session = self._get_smartrow_session()
                data = session.rowing_data if session else RowingData()
                commands = self._build_rowing_commands(effect, data, brightness)
                now = self._hass.loop.time()
                throttled = (
                    sent is not None
                    and data.active
                    and sent_active
                    and now - last_write < MIN_UPDATE_SECONDS.get(effect, 0)
                )
                needs_update = commands != sent and not throttled
                # Stay connected between strokes and before the first one, so
                # that updates are not delayed by connecting.
                keep_connected = session is not None and session.connected
                try:
                    if client is not None and not client.is_connected:
                        client = None
                    if client is None and (needs_update or keep_connected):
                        client = await self._async_connect()
                    if needs_update:
                        await self._async_write_to(client, _changed(commands, sent))
                        sent = commands
                        sent_active = data.active
                        last_write = now
                    elif (
                        client is not None
                        and not keep_connected
                        and now - last_write > ROWING_IDLE_DISCONNECT_SECONDS
                    ):
                        await self._async_disconnect(client)
                        client = None
                except (BleakError, TimeoutError, HomeAssistantError):
                    _LOGGER.debug("Unable to update the rowing effect", exc_info=True)
                    if client is not None:
                        await self._async_disconnect(client)
                        client = None
                    sent = None
                    await asyncio.sleep(ROWING_RETRY_SECONDS)
        finally:
            if client is not None:
                await self._async_disconnect(client)

    async def _async_write_effect(
        self, effect: str, rgb_color: tuple[int, int, int], brightness: int
    ) -> None:
        """Build, upload, and start a registered device-side effect."""
        try:
            native_effect = build_effect(effect, rgb_color, brightness)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        first_timeline, second_timeline = timeline_commands(
            native_effect.animation_id, list(native_effect.timeline)
        )
        await self._async_write_commands(
            pixel_frame_command(NATIVE_FRAME_ID, list(native_effect.pixels)),
            first_timeline,
            second_timeline,
            start_frame_command(native_effect.animation_id),
        )

    async def async_set_pixels(self, pixels: list[list[int]]) -> None:
        """Set up to 52 LEDs independently, in physical ring order."""
        try:
            rgb_pixels = [tuple(pixel) for pixel in pixels]
            commands = still_image_commands(
                STILL_ANIMATION_ID, NATIVE_FRAME_ID, rgb_pixels
            )
        except (TypeError, ValueError) as err:
            raise HomeAssistantError("pixels must contain at most 52 RGB triplets") from err
        async with self._command_lock:
            await self._async_stop_rowing_effect()
            await self._async_write_commands(*commands)
            self._effect = EFFECT_OFF
            self._is_on = any(any(pixel) for pixel in rgb_pixels)
            self.async_write_ha_state()

    async def _async_write_color(self, red: int, green: int, blue: int) -> None:
        """Connect through HA's nearest capable Bluetooth adapter and write a colour."""
        await self._async_write_commands(solid_color_command(red, green, blue))

    async def _async_write_commands(self, *commands: bytes) -> None:
        """Write protocol commands over a short-lived connection."""
        try:
            client = await self._async_connect()
            try:
                await self._async_write_to(client, commands)
            finally:
                await self._async_disconnect(client)
        except (BleakError, TimeoutError) as err:
            _LOGGER.debug("Unable to write to the LightRing", exc_info=True)
            raise HomeAssistantError(f"Unable to control {DEVICE_NAME}") from err

    async def _async_connect(self) -> BleakClientWithServiceCache:
        """Connect through HA's nearest connectable Bluetooth adapter."""
        return await establish_connection(
            BleakClientWithServiceCache,
            self._get_ble_device(),
            DEVICE_NAME,
            max_attempts=1,
        )

    @staticmethod
    async def _async_write_to(
        client: BleakClientWithServiceCache, commands: tuple[bytes, ...]
    ) -> None:
        for command in commands:
            await client.write_gatt_char(
                CONTROL_CHARACTERISTIC_UUID, command, response=True
            )

    async def _async_disconnect(self, client: BleakClientWithServiceCache) -> None:
        """Disconnect a client without hiding the result of a successful write."""
        try:
            await client.disconnect()
        except (BleakError, TimeoutError):
            _LOGGER.debug("Unable to cleanly disconnect the LightRing", exc_info=True)

    def _get_ble_device(self) -> BLEDevice:
        """Get a device routed through Home Assistant's Bluetooth infrastructure."""
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, self._address, connectable=True
        )
        if ble_device is None:
            raise HomeAssistantError(
                f"No connectable Bluetooth proxy can currently reach {DEVICE_NAME}"
            )
        return ble_device
