"""SmartRow telemetry sensors."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_ADDRESS
from .smartrow_session import SmartRowSession, smartrow_device_info

TELEMETRY = SensorEntityDescription(
    key="telemetry_capture",
    name="Telemetry capture",
    icon="mdi:bluetooth-transfer",
)

FORCE_CURVE = SensorEntityDescription(
    key="stroke_force_curve",
    name="Stroke force curve",
    icon="mdi:chart-bell-curve-cumulative",
)


def _power(key: str, name: str) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        name=name,
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    )


def _duration(key: str, name: str) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        name=name,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
    )


METRICS = (
    _power("power", "Power"),
    _power("average_power", "Average power"),
    SensorEntityDescription(
        key="stroke_rate",
        name="Stroke rate",
        native_unit_of_measurement="spm",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="stroke_count",
        name="Stroke count",
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    SensorEntityDescription(
        key="work_per_stroke",
        name="Work per stroke",
        native_unit_of_measurement=UnitOfEnergy.JOULE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    _duration("stroke_time", "Stroke time"),
    _duration("split_time", "Split time"),
    _duration("average_split_time", "Average split time"),
    _duration("elapsed_time", "Elapsed time"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the SmartRow sensors."""
    session: SmartRowSession = entry.runtime_data
    async_add_entities(
        [
            SmartRowTelemetrySensor(session, entry, TELEMETRY),
            *(SmartRowMetricSensor(session, entry, metric) for metric in METRICS),
            SmartRowForceCurveSensor(session, entry, FORCE_CURVE),
        ]
    )


class SmartRowSensor(SensorEntity):
    """Base for sensors that mirror the shared SmartRow session."""

    _attr_should_poll = False

    def __init__(
        self,
        session: SmartRowSession,
        entry: ConfigEntry,
        description: SensorEntityDescription,
    ) -> None:
        self.entity_description = description
        self._session = session
        self._attr_unique_id = f"{entry.data[CONF_ADDRESS]}_{description.key}"
        self._attr_device_info = smartrow_device_info(entry)

    async def async_added_to_hass(self) -> None:
        """Follow session updates while the entity is enabled."""
        self.async_on_remove(self._session.async_add_listener(self.async_write_ha_state))


class SmartRowTelemetrySensor(SmartRowSensor):
    """Expose the connection status and the latest raw telemetry."""

    # These change with every packet and would bloat the recorder database.
    _unrecorded_attributes = frozenset(
        {"last_packet", "last_text", "last_notification", "packet_count", "rssi"}
    )

    @property
    def native_value(self) -> str:
        """Return the session status."""
        return self._session.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the latest raw telemetry for troubleshooting."""
        return dict(self._session.diagnostics)


class SmartRowMetricSensor(SmartRowSensor):
    """Expose one metric decoded from SmartRow telemetry."""

    @property
    def native_value(self) -> float | int | None:
        """Return the latest decoded value."""
        return self._session.metrics.get(self.entity_description.key)


class SmartRowForceCurveSensor(SmartRowSensor):
    """Expose the latest 24-point SmartRow stroke-force curve."""

    @property
    def native_value(self) -> int | None:
        """Return the peak of the latest curve."""
        return max(self._session.force_curve, default=None)

    @property
    def extra_state_attributes(self) -> dict[str, list[int] | int]:
        """Return the curve points in stroke order."""
        points = self._session.force_curve
        return {"points": points, "sample_count": len(points)}
