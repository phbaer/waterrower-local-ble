"""Tests for estimating stroke times from late reports."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
import unittest

MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components" / "waterrower_ble" / "stroke_clock.py"
)
SPEC = importlib.util.spec_from_file_location("stroke_clock", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
StrokeClock = MODULE.StrokeClock


class StrokeClockTest(unittest.TestCase):
    """Check the estimated phase and interval."""

    def test_prompt_reports_are_followed_exactly(self) -> None:
        clock = StrokeClock()
        for count in range(1, 6):
            clock.report(count * 2.5, count, 24)
        since, interval = clock.read(13)
        self.assertAlmostEqual(since, 0.5)
        self.assertEqual(interval, 2.5)

    def test_reports_rounded_to_two_seconds_keep_a_steady_beat(self) -> None:
        """Every estimate must stay near a real stroke, unlike the reports."""
        clock = StrokeClock()
        errors = []
        reports = {math.ceil(count * 2.5 / 2) * 2: count for count in range(1, 60)}
        for now, count in reports.items():
            clock.report(now, count, 24)
            errors.append(now - clock.read(now)[0] - count * 2.5)
        settled = errors[15:]
        self.assertLess(max(settled) - min(settled), 0.5)
        self.assertLess(max(map(abs, settled)), 0.8)

    def test_prediction_stops_when_reports_stop(self) -> None:
        clock = StrokeClock()
        clock.report(0, 1, 24)
        self.assertIsNotNone(clock.read(4.9)[1])
        self.assertEqual(clock.read(5.1), (5.1, None))

    def test_restarts_after_a_pause_a_reset_or_an_unknown_rate(self) -> None:
        for now, count, rate in ((30, 3, 24), (4, 1, 24), (4, 3, 0)):
            with self.subTest(now=now, count=count, rate=rate):
                clock = StrokeClock()
                clock.report(0, 1, 24)
                clock.report(2.5, 2, 24)
                clock.report(now, count, rate)
                self.assertEqual(clock.read(now)[0], 0)
