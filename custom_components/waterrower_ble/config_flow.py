"""Config flow for WaterRower Local BLE."""

from __future__ import annotations

from typing import Any

from homeassistant import config_entries
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.const import UnitOfPower, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)
import voluptuous as vol

from .const import (
    CONF_ADDRESS,
    CONF_DEVICE_TYPE,
    CONF_FULL_SCALE_POWER,
    CONF_RHYTHM_LEAD,
    DEVICE_NAME,
    DEVICE_TYPE_LIGHTRING,
    DEVICE_TYPE_SMARTROW,
    DOMAIN,
    LOCAL_NAME,
    SMARTROW_DEVICE_NAME,
    SMARTROW_LOCAL_NAME,
)
from .rowing_effects import (
    DEFAULT_FULL_SCALE_POWER_WATTS,
    DEFAULT_RHYTHM_LEAD_SECONDS,
)

MIN_FULL_SCALE_POWER_WATTS = 50
MAX_FULL_SCALE_POWER_WATTS = 1000
MAX_RHYTHM_LEAD_SECONDS = 2

DEVICE_TYPES = {
    LOCAL_NAME: (DEVICE_TYPE_LIGHTRING, DEVICE_NAME),
    SMARTROW_LOCAL_NAME: (DEVICE_TYPE_SMARTROW, SMARTROW_DEVICE_NAME),
}


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle Bluetooth discovery of supported WaterRower devices."""

    VERSION = 1

    _discovery_info: BluetoothServiceInfoBleak | None = None

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        """Only the LightRing has options."""
        return config_entry.data.get(CONF_DEVICE_TYPE) != DEVICE_TYPE_SMARTROW

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> LightRingOptionsFlow:
        """Return the LightRing options flow."""
        return LightRingOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow setup from the Add Integration user interface."""
        await bluetooth.async_request_active_scan(self.hass)
        discovered = {
            info.address: info
            for info in bluetooth.async_discovered_service_info(
                self.hass, connectable=True
            )
            if info.name in DEVICE_TYPES and not self._is_configured(info)
        }

        errors: dict[str, str] = {}
        # Submitting the "no devices" form carries no address and just rescans.
        if user_input is not None and CONF_ADDRESS in user_input:
            discovery_info = discovered.get(user_input[CONF_ADDRESS])
            if discovery_info is not None:
                return await self._async_create_entry(discovery_info)
            errors["base"] = "device_not_found"

        if not discovered:
            errors.setdefault("base", "no_devices")
            schema = vol.Schema({})
        else:
            schema = self._user_schema(discovered)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a Bluetooth discovery."""
        if discovery_info.name not in DEVICE_TYPES:
            return self.async_abort(reason="not_supported")
        if self._is_configured(discovery_info):
            return self.async_abort(reason="already_configured")
        # Claims the address, so repeated adverts cannot open a second flow and
        # users can ignore the device.
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()

        self._discovery_info = discovery_info
        self.context["title_placeholders"] = {
            "name": DEVICE_TYPES[discovery_info.name][1],
        }
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm a Bluetooth-discovered WaterRower device."""
        if user_input is not None:
            assert self._discovery_info is not None
            return await self._async_create_entry(self._discovery_info)

        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={
                "name": (
                    DEVICE_TYPES[self._discovery_info.name][1]
                    if self._discovery_info and self._discovery_info.name in DEVICE_TYPES
                    else DEVICE_NAME
                ),
            },
        )

    async def _async_create_entry(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Create a device-specific entry after it was selected or discovered."""
        # A user-started setup takes precedence over a pending discovery.
        await self.async_set_unique_id(discovery_info.address, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=DEVICE_TYPES[discovery_info.name][1],
            data={
                CONF_ADDRESS: discovery_info.address,
                CONF_DEVICE_TYPE: DEVICE_TYPES[discovery_info.name][0],
            },
        )

    def _is_configured(self, discovery_info: BluetoothServiceInfoBleak) -> bool:
        """Return whether discovery should be suppressed for this device.

        LightRing BF uses a stable address, so its address is the unique ID.
        SmartRow may rotate its address; after one SmartRow entry exists,
        suppress further SmartRow discovery instead of showing the same device
        again under a new address.
        """
        configured_entries = self._async_current_entries()
        if any(
            entry.data.get(CONF_ADDRESS) == discovery_info.address
            for entry in configured_entries
        ):
            return True
        return discovery_info.name == SMARTROW_LOCAL_NAME and any(
            entry.data.get(CONF_DEVICE_TYPE) == DEVICE_TYPE_SMARTROW
            for entry in configured_entries
        )

    @staticmethod
    def _user_schema(
        discovered: dict[str, BluetoothServiceInfoBleak],
    ) -> vol.Schema:
        """Build the selector for currently reachable WaterRower devices."""
        return vol.Schema(
            {
                vol.Required(CONF_ADDRESS): vol.In(
                    {
                        address: f"{DEVICE_TYPES[info.name][1]} ({address})"
                        for address, info in discovered.items()
                    }
                )
            }
        )


class LightRingOptionsFlow(OptionsFlow):
    """Configure how the LightRing displays rowing data."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the LightRing options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options
        watts = NumberSelector(
            NumberSelectorConfig(
                min=MIN_FULL_SCALE_POWER_WATTS,
                max=MAX_FULL_SCALE_POWER_WATTS,
                step=10,
                unit_of_measurement=UnitOfPower.WATT,
                mode=NumberSelectorMode.BOX,
            )
        )
        seconds = NumberSelector(
            NumberSelectorConfig(
                min=0,
                max=MAX_RHYTHM_LEAD_SECONDS,
                step=0.1,
                unit_of_measurement=UnitOfTime.SECONDS,
                mode=NumberSelectorMode.SLIDER,
            )
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_FULL_SCALE_POWER,
                        default=options.get(
                            CONF_FULL_SCALE_POWER, DEFAULT_FULL_SCALE_POWER_WATTS
                        ),
                    ): vol.All(watts, vol.Coerce(int)),
                    vol.Required(
                        CONF_RHYTHM_LEAD,
                        default=options.get(
                            CONF_RHYTHM_LEAD, DEFAULT_RHYTHM_LEAD_SECONDS
                        ),
                    ): seconds,
                }
            ),
        )
