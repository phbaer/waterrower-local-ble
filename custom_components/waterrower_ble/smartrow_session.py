"""SmartRow BLE session shared by all SmartRow entities."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import logging
from math import inf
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
from .smartrow_link import (
    LinkMonitor,
    has_unnamed_candidate,
    is_fresh,
    latest_advertisement,
    retry_delay,
)
from .smartrow_protocol import (
    ForceCurveAssembler,
    FrameAssembler,
    decode_curve_frame,
    decode_frame,
    key_for_challenge,
)
from .stroke_clock import StrokeClock

_LOGGER = logging.getLogger(__name__)

DEVICE_POLL_SECONDS = 1
# Try a device that Home Assistant still lists, but no longer hears, this often.
STALE_RETRY_SECONDS = 60
ACTIVE_SCAN_INTERVAL_SECONDS = 300
CANDIDATE_SCAN_INTERVAL_SECONDS = 30
ACKNOWLEDGEMENT_TIMEOUT_SECONDS = 3
ACKNOWLEDGEMENT_ATTEMPTS = 3
# Rowing counts as paused when no stroke completes within this time.
STROKE_TIMEOUT_SECONDS = 10


class SmartRowLinkLost(BleakError):
    """A connection that ended or never became usable; the text says why."""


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

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self.status = "waiting"
        self.diagnostics: dict[str, Any] = {
            "last_packet": None,
            "last_text": None,
            "last_notification": None,
            "packet_count": 0,
            "last_error": None,
            "rssi": None,
        }
        self.metrics: dict[str, float | int] = {}
        self.force_curve: list[int] = []
        self._last_stroke_at: float | None = None
        self._stroke_clock = StrokeClock()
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
        self._monitor = LinkMonitor(hass.loop.time())
        # Interrupts whatever the session is waiting for.
        self._wake = asyncio.Event()
        self._reconnect_requested = False
        self._last_attempt = -inf
        self._last_scan = -inf
        self._scan_task: asyncio.Task[None] | None = None

    @callback
    def async_start(self) -> None:
        """Begin looking for SmartRow and subscribing to its telemetry."""
        self._unsubscribers = [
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
        tasks = [task for task in (self._task, self._scan_task) if task is not None]
        self._task = self._scan_task = None
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)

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
        self._queue_command(SMARTROW_START_SESSION_COMMAND)

    @callback
    def async_reconnect(self) -> None:
        """Drop any connection and look for SmartRow again right away."""
        self._reconnect_requested = True
        self._wake.set()

    @property
    def connected(self) -> bool:
        """Return whether the SmartRow is connected, rowing or not."""
        return self._connected

    @property
    def rowing_data(self) -> RowingData:
        """Return the telemetry for live effects; inactive when not rowing."""
        if not self._connected or self._last_stroke_at is None:
            return RowingData()
        now = self._hass.loop.time()
        if now - self._last_stroke_at > STROKE_TIMEOUT_SECONDS:
            return RowingData()
        seconds_since_stroke, stroke_interval = self._stroke_clock.read(now)
        return RowingData(
            active=True,
            power=self.metrics.get("power", 0),
            seconds_since_stroke=seconds_since_stroke,
            stroke_interval=stroke_interval,
            peak_forces=tuple(self._peak_forces),
        )

    @callback
    def _async_notify_listeners(self) -> None:
        for listener in tuple(self._listeners):
            listener()

    @callback
    def _async_set_status(self, status: str) -> None:
        if status == self.status != "receiving":
            return
        self.status = status
        self._async_notify_listeners()

    async def _async_run(self) -> None:
        """Keep a subscription while SmartRow is available, until cancelled."""
        failures = 0
        while True:
            advertisement = await self._async_wait_for_device()
            self.diagnostics["rssi"] = advertisement.rssi
            self._async_set_status("connecting")
            self._monitor = LinkMonitor(self._hass.loop.time())
            try:
                await self._async_run_connection(advertisement.device)
            except SmartRowLinkLost as err:
                self.diagnostics["last_error"] = str(err)
                _LOGGER.debug("SmartRow connection ended: %s", err)
            except (BleakError, TimeoutError, OSError, EOFError) as err:
                # The text can contain the address, so expose only the type.
                self.diagnostics["last_error"] = type(err).__name__
                _LOGGER.debug("SmartRow connection failed", exc_info=True)
            except Exception as err:  # An unexpected error must not end the retries.
                self.diagnostics["last_error"] = type(err).__name__
                if failures == 0:
                    _LOGGER.exception("Unexpected SmartRow connection error")
            failures = 0 if self._monitor.received else failures + 1
            self._last_attempt = self._hass.loop.time()
            self._async_set_status("unavailable")
            if not self._reconnect_requested:
                self._wake.clear()
                await self._async_wait_for_wake(retry_delay(failures))

    async def _async_wait_for_wake(self, seconds: float) -> None:
        """Wait, but return early when something needs attention."""
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=seconds)
        except TimeoutError:
            pass

    async def _async_run_connection(self, ble_device: BLEDevice) -> None:
        """Run one connection until it fails or the session is cancelled."""
        disconnected = asyncio.Event()

        def on_disconnect(_: BleakClientWithServiceCache) -> None:
            disconnected.set()
            self._wake.set()

        # One attempt at a time, so that each uses the latest advertisement.
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            SMARTROW_DEVICE_NAME,
            disconnected_callback=on_disconnect,
            max_attempts=1,
        )
        try:
            self._reset_connection_state()
            # A request made while connecting is satisfied by this connection.
            self._reconnect_requested = False
            self._connected = True
            await client.start_notify(
                SMARTROW_TELEMETRY_CHARACTERISTIC_UUID, self._notification_handler
            )
            await self._async_start_session(client)
            _LOGGER.debug("Listening for SmartRow telemetry")
            self._async_set_status("listening")
            await self._async_exchange(client, disconnected)
        finally:
            self._connected = False
            try:
                if not self._monitor.received:
                    # Outdated cached services would break every later attempt.
                    await client.clear_cache()
                await client.disconnect()
            except (BleakError, TimeoutError, OSError, EOFError):
                _LOGGER.debug("Unable to cleanly disconnect SmartRow", exc_info=True)

    def _reset_connection_state(self) -> None:
        """Drop partial frames and commands left over from an old connection."""
        self._frames = FrameAssembler()
        self._curve = ForceCurveAssembler()
        self._command_queue = asyncio.Queue()
        self._keylock_response = None
        self._last_stroke_at = None
        self._stroke_clock = StrokeClock()
        self._peak_forces.clear()
        self._initialised_event.clear()

    @callback
    def _queue_command(self, command: bytes) -> None:
        """Send a command as soon as the connection is free."""
        self._command_queue.put_nowait(command)
        self._wake.set()

    async def _async_exchange(
        self, client: BleakClientWithServiceCache, disconnected: asyncio.Event
    ) -> None:
        """Send heartbeats and queued commands until the connection is lost."""
        next_heartbeat = self._hass.loop.time()
        while True:
            self._wake.clear()
            now = self._hass.loop.time()
            if disconnected.is_set():
                raise SmartRowLinkLost("disconnected")
            if self._reconnect_requested:
                raise SmartRowLinkLost("reconnect requested")
            if self._monitor.is_silent(now):
                raise SmartRowLinkLost("stopped responding")
            if now >= next_heartbeat:
                await self._async_write_command(client, SMARTROW_HEARTBEAT_COMMAND)
                next_heartbeat = now + SMARTROW_HEARTBEAT_INTERVAL_SECONDS
            while not self._command_queue.empty():
                await self._async_write_command(client, self._command_queue.get_nowait())
            await self._async_wait_for_wake(
                max(0, next_heartbeat - self._hass.loop.time())
            )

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
        for _ in range(ACKNOWLEDGEMENT_ATTEMPTS):
            await self._async_write_command(client, SMARTROW_HEARTBEAT_COMMAND)
            try:
                await asyncio.wait_for(
                    self._initialised_event.wait(),
                    timeout=ACKNOWLEDGEMENT_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                continue
            await self._async_write_command(client, SMARTROW_START_SESSION_COMMAND)
            return
        if not self._monitor.received:
            raise SmartRowLinkLost("no response")
        _LOGGER.debug("SmartRow sends data but did not acknowledge its heartbeat")

    async def _async_wait_for_device(self) -> BluetoothServiceInfoBleak:
        """Return SmartRow's latest advertisement once it is worth connecting.

        This polls because Home Assistant does not call back for a repeated
        identical advertisement, which is what a returning SmartRow sends.
        """
        while True:
            self._wake.clear()
            requested = self._reconnect_requested
            self._reconnect_requested = False
            now = self._hass.loop.time()
            advertisements = list(
                bluetooth.async_discovered_service_info(self._hass, connectable=True)
            )
            latest = latest_advertisement(advertisements, SMARTROW_LOCAL_NAME)
            if latest is not None and (
                requested
                or is_fresh(latest, now, self._last_attempt)
                or now - self._last_attempt >= STALE_RETRY_SECONDS
            ):
                return latest
            scan_interval = (
                CANDIDATE_SCAN_INTERVAL_SECONDS
                if has_unnamed_candidate(advertisements, SMARTROW_SERVICE_UUID, now)
                else ACTIVE_SCAN_INTERVAL_SECONDS
            )
            if requested or now - self._last_scan >= scan_interval:
                self._async_start_active_scan(now)
            self._async_set_status("waiting")
            await self._async_wait_for_wake(DEVICE_POLL_SECONDS)

    @callback
    def _async_start_active_scan(self, now: float) -> None:
        """Ask scanners for device names, which passive scans can miss."""
        self._last_scan = now
        if self._scan_task is None or self._scan_task.done():
            self._scan_task = self._hass.async_create_background_task(
                bluetooth.async_request_active_scan(self._hass), "SmartRow active scan"
            )

    @callback
    def _notification_handler(self, _: Any, data: bytearray) -> None:
        """Decode every frame completed by one BLE notification."""
        self._monitor.record(self._hass.loop.time())
        self.diagnostics["last_notification"] = bytes(data).hex()
        for frame in self._frames.feed(bytes(data)):
            if frame:
                self._handle_frame(frame)
            else:
                self._monitor.acknowledge()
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
            if strokes > 0 and strokes != self.metrics.get("stroke_count"):
                self._last_stroke_at = self._hass.loop.time()
                self._stroke_clock.report(
                    self._last_stroke_at, strokes, metrics["stroke_rate"]
                )
            self.metrics.update(metrics)
        fragment = decode_curve_frame(text)
        if fragment is not None and (curve := self._curve.add(*fragment)) is not None:
            self.force_curve = curve
            self._peak_forces.append(max(curve))

    def _queue_protocol_response(self, frame: str) -> None:
        """Continue the v3 telemetry handshake from complete text frames."""
        if frame.startswith("SmartRow 'V3."):
            self._queue_command(SMARTROW_CONFIG_REQUEST_COMMAND)
            self._queue_command(SMARTROW_REMOTE_REQUEST_COMMAND)
        elif "E>" in frame:
            self._queue_command(SMARTROW_KEYLOCK_REQUEST_COMMAND)
        elif frame.startswith("KEYLOCK"):
            key = key_for_challenge(frame)
            if key is not None:
                self._keylock_response = key
                self._queue_command(f"\r{key}\r".encode())
            else:
                _LOGGER.warning("SmartRow sent an invalid key-lock challenge")
        elif self._keylock_response is not None and frame == self._keylock_response:
            self._keylock_response = None
            self._queue_command(SMARTROW_START_SESSION_COMMAND)
