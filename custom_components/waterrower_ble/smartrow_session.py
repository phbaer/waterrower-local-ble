"""SmartRow BLE session shared by all SmartRow entities."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import logging
from statistics import median
from typing import Any

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo

from .const import (
    CONF_ADDRESS,
    MANUFACTURER,
    SMARTROW_COMMAND_CHARACTERISTIC_UUID,
    SMARTROW_CONFIG_REQUEST_COMMAND,
    SMARTROW_DEVICE_NAME,
    SMARTROW_HEARTBEAT_COMMAND,
    SMARTROW_HEARTBEAT_INTERVAL_SECONDS,
    SMARTROW_KEYLOCK_REQUEST_COMMAND,
    SMARTROW_LOCAL_NAME,
    SMARTROW_MODEL,
    SMARTROW_REMOTE_REQUEST_COMMAND,
    SMARTROW_SERVICE_UUID,
    SMARTROW_START_SESSION_COMMAND,
    SMARTROW_TELEMETRY_CHARACTERISTIC_UUID,
)
from .rowing_effects import CONSISTENCY_STROKES, RowingData
from .smartrow_protocol import (
    ForceCurveAssembler,
    FrameAssembler,
    decode_curve_frame,
    decode_frame,
    key_for_challenge,
)

_LOGGER = logging.getLogger(__name__)

RECONNECT_DELAY_SECONDS = 10
DEVICE_WAIT_SECONDS = 10
ACKNOWLEDGEMENT_TIMEOUT_SECONDS = 3
# Rowing counts as paused when no stroke completes within this time.
STROKE_TIMEOUT_SECONDS = 10


def smartrow_device_info(entry: ConfigEntry) -> DeviceInfo:
    """Return the device shared by every entity of a SmartRow entry."""
    return DeviceInfo(
        connections={(CONNECTION_BLUETOOTH, entry.data[CONF_ADDRESS])},
        manufacturer=MANUFACTURER,
        model=SMARTROW_MODEL,
        name=SMARTROW_DEVICE_NAME,
    )


class SmartRowSession:
    """Own the SmartRow connection, handshake, and latest decoded telemetry.

    The session belongs to the config entry rather than to an entity, so
    disabling one entity does not stop telemetry for the others.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        # SmartRow may rotate its address; this tracks the current one.
        self._address: str = entry.data[CONF_ADDRESS]
        self.status = "waiting"
        self.diagnostics: dict[str, Any] = {
            "last_packet": None,
            "last_text": None,
            "last_notification": None,
            "packet_count": 0,
        }
        self.metrics: dict[str, float | int] = {}
        self.force_curve: list[int] = []
        self._last_stroke_at: float | None = None
        self._stroke_intervals: deque[float] = deque(maxlen=3)
        # The latest stroke and the ones it is compared with.
        self._peak_forces: deque[int] = deque(maxlen=CONSISTENCY_STROKES + 1)
        self._frames = FrameAssembler()
        self._curve = ForceCurveAssembler()
        self._command_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._keylock_response: str | None = None
        self._listeners: set[Callable[[], None]] = set()
        self._task: asyncio.Task[None] | None = None
        self._unsubscribers: list[Callable[[], None]] = []
        self._connected = False
        self._initialised_event = asyncio.Event()
        self._device_available = asyncio.Event()
        self._current_ble_device: BLEDevice | None = None

    @callback
    def async_start(self) -> None:
        """Watch for advertisements and begin the telemetry subscription."""
        self._unsubscribers = [
            bluetooth.async_register_callback(
                self._hass,
                self._async_bluetooth_callback,
                {"local_name": SMARTROW_LOCAL_NAME, "connectable": True},
                bluetooth.BluetoothScanningMode.ACTIVE,
            ),
            self._hass.bus.async_listen(
                EVENT_HOMEASSISTANT_STOP, self._async_handle_hass_stop
            ),
        ]
        self._task = self._hass.async_create_background_task(
            self._async_run(), "SmartRow telemetry session"
        )

    async def async_stop(self) -> None:
        """Stop the subscription and wait until the device is disconnected."""
        while self._unsubscribers:
            self._unsubscribers.pop()()
        if self._task is not None:
            self._task.cancel()
            await asyncio.wait([self._task])
            self._task = None

    async def _async_handle_hass_stop(self, _: Event) -> None:
        await self.async_stop()

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call the listener after each update; return its unsubscriber."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def async_stop_session(self) -> None:
        """Queue the observed stop/reset command for the active session."""
        if not self._connected:
            # Queuing it now would reset whichever workout is connected next.
            raise HomeAssistantError(f"{SMARTROW_DEVICE_NAME} is not connected")
        self._command_queue.put_nowait(SMARTROW_START_SESSION_COMMAND)

    @property
    def connected(self) -> bool:
        """Return whether the SmartRow is connected, rowing or not."""
        return self._connected

    @property
    def rowing_data(self) -> RowingData:
        """Return the telemetry for live effects; inactive when not rowing."""
        if not self._connected or self._last_stroke_at is None:
            return RowingData()
        seconds_since_stroke = self._hass.loop.time() - self._last_stroke_at
        if seconds_since_stroke > STROKE_TIMEOUT_SECONDS:
            return RowingData()
        return RowingData(
            active=True,
            power=self.metrics.get("power", 0),
            seconds_since_stroke=seconds_since_stroke,
            stroke_interval=(
                median(self._stroke_intervals) if self._stroke_intervals else None
            ),
            peak_forces=tuple(self._peak_forces),
        )

    @callback
    def _async_notify_listeners(self) -> None:
        for listener in tuple(self._listeners):
            listener()

    @callback
    def _async_set_status(self, status: str) -> None:
        self.status = status
        self._async_notify_listeners()

    async def _async_run(self) -> None:
        """Keep a subscription while SmartRow is available, until cancelled."""
        while True:
            try:
                ble_device = self._get_current_ble_device()
                if ble_device is None:
                    await self._async_wait_for_device()
                    continue
                await self._async_run_connection(ble_device)
            except (BleakError, TimeoutError):
                _LOGGER.debug("SmartRow is waiting to reconnect", exc_info=True)
            # Resolve again: the address or the best proxy may have changed.
            self._current_ble_device = None
            self._async_set_status("unavailable")
            await asyncio.sleep(RECONNECT_DELAY_SECONDS)

    async def _async_run_connection(self, ble_device: BLEDevice) -> None:
        """Run one connection until it fails or the session is cancelled."""
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            SMARTROW_DEVICE_NAME,
            max_attempts=3,
        )
        try:
            self._reset_connection_state()
            self._connected = True
            await client.start_notify(
                SMARTROW_TELEMETRY_CHARACTERISTIC_UUID, self._notification_handler
            )
            await self._async_start_session(client)
            _LOGGER.debug("Listening for SmartRow telemetry")
            self._async_set_status("listening")
            await self._async_send_heartbeats(client)
        finally:
            self._connected = False
            try:
                await client.disconnect()
            except (BleakError, TimeoutError):
                _LOGGER.debug("Unable to cleanly disconnect SmartRow", exc_info=True)

    def _reset_connection_state(self) -> None:
        """Drop partial frames and commands left over from an old connection."""
        self._frames = FrameAssembler()
        self._curve = ForceCurveAssembler()
        self._command_queue = asyncio.Queue()
        self._keylock_response = None
        self._last_stroke_at = None
        self._stroke_intervals.clear()
        self._peak_forces.clear()
        self._initialised_event.clear()

    async def _async_send_heartbeats(self, client: BleakClientWithServiceCache) -> None:
        """Keep telemetry enabled; a failed write ends the connection."""
        while True:
            await self._async_write_command(client, SMARTROW_HEARTBEAT_COMMAND)
            while not self._command_queue.empty():
                await self._async_write_command(client, self._command_queue.get_nowait())
            await asyncio.sleep(SMARTROW_HEARTBEAT_INTERVAL_SECONDS)

    async def _async_write_command(
        self, client: BleakClientWithServiceCache, command: bytes
    ) -> None:
        """Write one ASCII command to SmartRow without a GATT response."""
        await client.write_gatt_char(
            SMARTROW_COMMAND_CHARACTERISTIC_UUID, command, response=False
        )

    async def _async_start_session(self, client: BleakClientWithServiceCache) -> None:
        r"""Start a new SmartRow session after the heartbeat acknowledgement.

        ``\rV@\r`` is the observed session-start/reset command. It is
        intentionally sent once per new BLE connection, not per heartbeat.
        """
        await self._async_write_command(client, SMARTROW_HEARTBEAT_COMMAND)
        try:
            await asyncio.wait_for(
                self._initialised_event.wait(), timeout=ACKNOWLEDGEMENT_TIMEOUT_SECONDS
            )
        except TimeoutError:
            _LOGGER.warning("SmartRow did not acknowledge its telemetry heartbeat")
            return
        await self._async_write_command(client, SMARTROW_START_SESSION_COMMAND)

    @callback
    def _async_bluetooth_callback(
        self, discovery_info: BluetoothServiceInfoBleak, _: bluetooth.BluetoothChange
    ) -> None:
        """Keep the latest proxy-advertised device despite address rotation."""
        if SMARTROW_SERVICE_UUID not in discovery_info.service_uuids:
            return
        self._address = discovery_info.address
        self._current_ble_device = discovery_info.device
        self._device_available.set()

    async def _async_wait_for_device(self) -> None:
        """Wait briefly for the proxy callback instead of missing a short advert."""
        self._async_set_status("waiting")
        self._device_available.clear()
        try:
            await asyncio.wait_for(
                self._device_available.wait(), timeout=DEVICE_WAIT_SECONDS
            )
        except TimeoutError:
            pass

    def _get_current_ble_device(self) -> BLEDevice | None:
        """Resolve SmartRow again when its rotating address has changed."""
        if self._current_ble_device is not None:
            return self._current_ble_device
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, self._address, connectable=True
        )
        if ble_device is not None:
            return ble_device

        for discovery_info in bluetooth.async_discovered_service_info(
            self._hass, connectable=True
        ):
            if (
                discovery_info.name == SMARTROW_LOCAL_NAME
                and SMARTROW_SERVICE_UUID in discovery_info.service_uuids
            ):
                self._address = discovery_info.address
                return discovery_info.device
        return None

    @callback
    def _notification_handler(self, _: Any, data: bytearray) -> None:
        """Decode every frame completed by one BLE notification."""
        self.diagnostics["last_notification"] = bytes(data).hex()
        for frame in self._frames.feed(bytes(data)):
            if frame:
                self._handle_frame(frame)
            else:
                self._initialised_event.set()
        self._async_set_status("receiving")

    def _handle_frame(self, frame: bytes) -> None:
        """Update telemetry from one complete frame."""
        text = frame.decode("ascii", errors="replace")
        self.diagnostics["last_packet"] = frame.hex()
        self.diagnostics["last_text"] = text
        self.diagnostics["packet_count"] += 1

        self._queue_protocol_response(text)
        if (metrics := decode_frame(text)) is not None:
            strokes = metrics.get("stroke_count", 0)
            previous_strokes = self.metrics.get("stroke_count", 0)
            if strokes > 0 and strokes != previous_strokes:
                self._record_stroke(strokes - previous_strokes)
            self.metrics.update(metrics)
        fragment = decode_curve_frame(text)
        if fragment is not None and (curve := self._curve.add(*fragment)) is not None:
            self.force_curve = curve
            self._peak_forces.append(max(curve))

    def _record_stroke(self, new_strokes: int) -> None:
        """Track when strokes complete and how far apart they are."""
        now = self._hass.loop.time()
        if self._last_stroke_at is not None:
            elapsed = now - self._last_stroke_at
            if new_strokes < 0 or elapsed > STROKE_TIMEOUT_SECONDS:
                # A reset or a pause says nothing about the rhythm.
                self._stroke_intervals.clear()
            else:
                self._stroke_intervals.append(elapsed / new_strokes)
        self._last_stroke_at = now

    def _queue_protocol_response(self, frame: str) -> None:
        """Continue the v3 telemetry handshake from complete text frames."""
        if frame.startswith("SmartRow 'V3."):
            self._command_queue.put_nowait(SMARTROW_CONFIG_REQUEST_COMMAND)
            self._command_queue.put_nowait(SMARTROW_REMOTE_REQUEST_COMMAND)
        elif "E>" in frame:
            self._command_queue.put_nowait(SMARTROW_KEYLOCK_REQUEST_COMMAND)
        elif frame.startswith("KEYLOCK"):
            key = key_for_challenge(frame)
            if key is not None:
                self._keylock_response = key
                self._command_queue.put_nowait(f"\r{key}\r".encode())
            else:
                _LOGGER.warning("SmartRow sent an invalid key-lock challenge")
        elif self._keylock_response is not None and frame == self._keylock_response:
            self._keylock_response = None
            self._command_queue.put_nowait(SMARTROW_START_SESSION_COMMAND)
