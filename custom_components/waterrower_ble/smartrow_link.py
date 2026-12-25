"""Dependency-free rules for finding SmartRow and noticing a dead connection."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, TypeVar

# An advertisement older than this no longer proves that SmartRow is awake.
FRESH_ADVERTISEMENT_SECONDS = 30
MAX_RETRY_DELAY_SECONDS = 10
# Five missed heartbeat acknowledgements.
SILENCE_TIMEOUT_SECONDS = 10
# Acknowledgements that prove SmartRow answers every heartbeat.
REGULAR_ACKNOWLEDGEMENTS = 3


class Advertisement(Protocol):
    """The parts of Home Assistant's advertisement record used here."""

    name: str
    address: str
    service_uuids: list[str]
    time: float


AdvertisementT = TypeVar("AdvertisementT", bound=Advertisement)


def latest_advertisement(
    advertisements: Iterable[AdvertisementT], name: str
) -> AdvertisementT | None:
    """Return the newest advertisement with this name.

    SmartRow may rotate its address, so older addresses can linger.
    """
    return max(
        (item for item in advertisements if item.name == name),
        key=lambda item: item.time,
        default=None,
    )


def is_fresh(advertisement: Advertisement, now: float, last_attempt: float) -> bool:
    """Return whether SmartRow has advertised since the last attempt ended."""
    return (
        advertisement.time > last_attempt
        and now - advertisement.time <= FRESH_ADVERTISEMENT_SECONDS
    )


def has_unnamed_candidate(
    advertisements: Iterable[Advertisement], service_uuid: str, now: float
) -> bool:
    """Return whether a nearby device offers the service but no name yet.

    Passive scans can miss the name; an active scan asks the device for it.
    """
    return any(
        service_uuid in item.service_uuids
        and item.name in ("", item.address)
        and now - item.time <= FRESH_ADVERTISEMENT_SECONDS
        for item in advertisements
    )


def retry_delay(failures: int) -> int:
    """Return the pause before the next attempt, growing with each failure."""
    return min(2**failures, MAX_RETRY_DELAY_SECONDS)


class LinkMonitor:
    """Notice a connection that is open but has stopped delivering data."""

    def __init__(self, now: float) -> None:
        self._last_received = now
        self._acknowledgements = 0
        self.received = False

    def record(self, now: float) -> None:
        """Note that SmartRow sent something."""
        self._last_received = now
        self.received = True

    def acknowledge(self) -> None:
        """Note one heartbeat acknowledgement."""
        self._acknowledgements += 1

    def is_silent(self, now: float) -> bool:
        """Return whether a SmartRow that used to answer has stopped.

        One that never answers heartbeats regularly may just be idle.
        """
        return (
            self._acknowledgements >= REGULAR_ACKNOWLEDGEMENTS
            and now - self._last_received > SILENCE_TIMEOUT_SECONDS
        )
