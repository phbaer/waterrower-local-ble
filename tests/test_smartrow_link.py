"""Tests for finding SmartRow and noticing a dead connection."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components" / "waterrower_ble" / "smartrow_link.py"
)
SPEC = importlib.util.spec_from_file_location("smartrow_link", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
LINK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LINK)


def advert(time: float, name: str = "SmartRow", address: str = "A", uuids=("1234",)):
    return SimpleNamespace(
        name=name, address=address, service_uuids=list(uuids), time=time
    )


class DeviceSelectionTest(unittest.TestCase):
    """Check which advertisement is used, and when."""

    def test_newest_address_wins(self) -> None:
        old, new = advert(1), advert(5, address="B")
        self.assertIs(LINK.latest_advertisement([new, old], "SmartRow"), new)
        self.assertIsNone(LINK.latest_advertisement([advert(1, "Other")], "SmartRow"))

    def test_only_a_recent_advertisement_after_the_last_attempt_is_fresh(self) -> None:
        self.assertTrue(LINK.is_fresh(advert(100), now=101, last_attempt=99))
        self.assertFalse(LINK.is_fresh(advert(100), now=101, last_attempt=100))
        self.assertFalse(LINK.is_fresh(advert(100), now=131, last_attempt=0))

    def test_unnamed_device_with_the_service_is_a_candidate(self) -> None:
        def candidate(item) -> bool:
            return LINK.has_unnamed_candidate([item], "1234", now=10)

        self.assertTrue(candidate(advert(9, name="A")))
        self.assertTrue(candidate(advert(9, name="")))
        self.assertFalse(candidate(advert(9, name="Other")))
        self.assertFalse(candidate(advert(9, name="A", uuids=())))
        self.assertFalse(LINK.has_unnamed_candidate([advert(9, name="A")], "1234", 60))


class RetryTest(unittest.TestCase):
    """Check retry pauses and the detection of silent connections."""

    def test_delay_grows_to_its_limit(self) -> None:
        self.assertEqual([LINK.retry_delay(n) for n in (0, 1, 2, 3, 4, 50)],
                         [1, 2, 4, 8, 10, 10])

    def test_silence_counts_only_after_regular_acknowledgements(self) -> None:
        monitor = LINK.LinkMonitor(0)
        self.assertFalse(monitor.received)
        for now in (1, 3):
            monitor.record(now)
            monitor.acknowledge()
        self.assertTrue(monitor.received)
        self.assertFalse(monitor.is_silent(100))
        monitor.record(5)
        monitor.acknowledge()
        self.assertFalse(monitor.is_silent(15))
        self.assertTrue(monitor.is_silent(15.1))
        monitor.record(16)
        self.assertFalse(monitor.is_silent(20))


if __name__ == "__main__":
    unittest.main()
