"""Tests for effects driven by SmartRow telemetry."""

from __future__ import annotations

import importlib
from pathlib import Path
import sys
import types
import unittest

PACKAGE_NAME = "rowing_test_component"
package = types.ModuleType(PACKAGE_NAME)
package.__path__ = [
    str(Path(__file__).resolve().parents[1] / "custom_components" / "waterrower_ble")
]
sys.modules[PACKAGE_NAME] = package
effects = importlib.import_module(f"{PACKAGE_NAME}.rowing_effects")
RowingData = effects.RowingData
CURVE = tuple(range(0, 240, 10))


def _pixels(commands: tuple[bytes, ...]) -> list[tuple[int, int, int]]:
    """Return the RGB pixels of an uploaded frame."""
    body = commands[0][3:]
    return [(body[i + 1], body[i], body[i + 2]) for i in range(0, len(body), 3)]


class RowingEffectTest(unittest.TestCase):
    """Validate the commands produced for representative rowing data."""

    def test_extreme_data_always_produces_valid_commands(self) -> None:
        for name in effects.rowing_effect_names():
            for power, rate, curve in ((0, 0, ()), (999, 99.9, CURVE), (120, 24, (-16,) * 24)):
                for brightness in (0, 255):
                    with self.subTest(name=name, power=power, brightness=brightness):
                        data = RowingData(True, power, rate, curve)
                        commands = effects.build_rowing_effect(name, data, brightness)
                        self.assertEqual(len(commands[0]), 159)
                        self.assertEqual(commands[-1][0], 0x03)

    def test_everything_is_shown_through_a_timeline(self) -> None:
        """A physical ring shows nothing when started without a timeline."""
        for name in effects.rowing_effect_names():
            for data in (RowingData(), RowingData(True, 120, 24, CURVE)):
                with self.subTest(name=name, active=data.active):
                    commands = effects.build_rowing_effect(name, data, 255)
                    self.assertEqual([c[0] for c in commands], [0x02, 0x05, 0x0D, 0x03])
                    animation_id = commands[3][1]
                    self.assertGreater(animation_id, 0)
                    self.assertEqual({commands[1][-1], commands[2][-1]}, {animation_id})

    def test_idle_display_is_shared_and_dim(self) -> None:
        shown = {effects.build_rowing_effect(n, RowingData(), 255) for n in effects.rowing_effect_names()}
        self.assertEqual(len(shown), 1)
        self.assertEqual(set(_pixels(shown.pop())), {effects.IDLE_COLOR})

    def test_power_gauge_fills_with_power(self) -> None:
        def lit(power: float) -> int:
            commands = effects.build_rowing_effect("Rowing Power", RowingData(True, power), 255)
            return sum(any(pixel) for pixel in _pixels(commands))

        self.assertEqual([lit(0), lit(125), lit(250), lit(900)], [0, 26, 52, 52])

    def test_full_scale_power_rescales_gauge_and_rhythm(self) -> None:
        data = RowingData(True, 200, 24)
        gauge = effects.build_rowing_effect("Rowing Power", data, 255, 400)
        self.assertEqual(sum(any(pixel) for pixel in _pixels(gauge)), 26)
        rhythm = effects.build_rowing_effect("Rowing Rhythm", data, 255, 200)
        self.assertEqual(_pixels(rhythm)[0], (255, 0, 0))

    def test_force_curve_peak_is_brightest(self) -> None:
        data = RowingData(True, force_curve=CURVE)
        pixels = _pixels(effects.build_rowing_effect("Rowing Force Curve", data, 255))
        self.assertEqual(pixels[0], (0, 0, 0))
        self.assertEqual(pixels[-1], (255, 0, 0))

    def test_rhythm_matches_stroke_rate_and_ignores_jitter(self) -> None:
        def build(rate: float, power: float) -> tuple[bytes, ...]:
            return effects.build_rowing_effect("Rowing Rhythm", RowingData(True, power, rate), 255)

        duration_ms = int.from_bytes(build(24, 150)[1][1:3], "little")
        self.assertAlmostEqual(duration_ms * 52, 60_000 / 24, delta=26)
        self.assertEqual(build(24, 150), build(24.6, 155))
        self.assertNotEqual(build(24, 150), build(28, 150))
