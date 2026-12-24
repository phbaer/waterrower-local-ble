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


def _build(name: str, brightness: int = 255, full_scale: int = 200, **data) -> tuple[int, int, int]:
    return effects.build_rowing_effect(
        name, RowingData(active=True, **data), brightness, full_scale
    )


class RowingEffectTest(unittest.TestCase):
    """Validate the colour shown for representative rowing data."""

    def test_extreme_data_always_produces_valid_colours(self) -> None:
        for name in effects.rowing_effect_names():
            for power, peaks in ((0, ()), (-5, (0, 0)), (9999, (0, 1488))):
                for brightness in (0, 255):
                    with self.subTest(name=name, power=power, brightness=brightness):
                        color = _build(name, brightness, power=power, peak_forces=peaks)
                        self.assertTrue(all(0 <= component <= 255 for component in color))

    def test_idle_glow_does_not_depend_on_the_effect(self) -> None:
        for name in effects.rowing_effect_names():
            color = effects.build_rowing_effect(name, RowingData(), 255)
            self.assertEqual(color, effects.IDLE_COLOR)

    def test_power_zones_end_in_red_at_full_scale(self) -> None:
        zones = [_build("Rowing Power", power=p) for p in (49, 50, 100, 150, 199, 200)]
        self.assertEqual(
            zones,
            [effects.BLUE, effects.CYAN, effects.GREEN, effects.YELLOW, effects.YELLOW, effects.RED],
        )
        self.assertEqual(_build("Rowing Power", full_scale=400, power=200), effects.GREEN)

    def test_rhythm_flashes_then_fades(self) -> None:
        levels = [
            _build("Rowing Rhythm", power=300, seconds_since_stroke=t)[0]
            for t in (0, 0.4, 0.7, 1, 5)
        ]
        self.assertEqual(levels, [255, 115, 51, 20, 20])

    def test_consistency_compares_with_previous_strokes(self) -> None:
        for latest, expected in ((105, "GREEN"), (120, "RED"), (80, "BLUE")):
            with self.subTest(latest=latest):
                color = _build("Rowing Consistency", peak_forces=(90, 110, latest))
                self.assertEqual(color, getattr(effects, expected))
        self.assertEqual(_build("Rowing Consistency"), effects.GREEN)
