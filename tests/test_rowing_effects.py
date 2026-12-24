"""Tests for effects driven by SmartRow telemetry."""

from __future__ import annotations

import colorsys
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
RowingSettings = effects.RowingSettings
DEFAULTS = RowingSettings()


def _build(
    name: str, brightness: int = 255, settings=DEFAULTS, **data
) -> tuple[bytes, ...]:
    return effects.build_rowing_effect(
        name, RowingData(active=True, **data), brightness, settings
    )


def _shown(color: tuple[int, int, int]) -> tuple[bytes, ...]:
    return effects._shimmer(color, 255)


class RowingEffectTest(unittest.TestCase):
    """Validate the commands for representative rowing data."""

    def test_extreme_data_never_fails(self) -> None:
        for name in effects.rowing_effect_names():
            for power, peaks, interval in ((0, (), None), (-5, (0, 0), 0.01), (9999, (0, 1488), 9)):
                for brightness in (0, 255):
                    with self.subTest(name=name, power=power, brightness=brightness):
                        self.assertTrue(
                            _build(name, brightness, power=power, peak_forces=peaks, stroke_interval=interval)
                        )

    def test_idle_glow_does_not_depend_on_the_effect(self) -> None:
        for name in effects.rowing_effect_names():
            commands = effects.build_rowing_effect(name, RowingData(), 255)
            self.assertEqual(commands, _shown(effects.IDLE_COLOR))

    def test_power_zones_run_from_green_to_red_at_full_scale(self) -> None:
        for power, zone in ((49, 0), (50, 1), (100, 2), (199, 3), (200, 4), (900, 4)):
            with self.subTest(power=power):
                self.assertEqual(_build("Rowing Power", power=power), _shown(effects.POWER_ZONES[zone]))
        self.assertEqual(
            _build("Rowing Power", settings=RowingSettings(400), power=200), _shown(effects.YELLOW)
        )

    def test_shimmer_keeps_zones_distinct(self) -> None:
        """No LED may drift past the midpoint towards a neighbouring zone."""
        def hue(color) -> float:
            value = colorsys.rgb_to_hsv(*(part / 255 for part in color))[0]
            return value - 1 if value > 0.9 else value

        zones = [hue(color) for color in effects.POWER_ZONES]
        for index, color in enumerate(effects.POWER_ZONES):
            body = _shown(color)[0][3:]
            hues = [hue((body[i + 1], body[i], body[i + 2])) for i in range(0, len(body), 3)]
            for neighbour in zones[max(index - 1, 0) : index] + zones[index + 1 : index + 2]:
                midpoint = (zones[index] + neighbour) / 2
                with self.subTest(zone=index, neighbour=neighbour):
                    self.assertTrue(all((h > midpoint) == (zones[index] > midpoint) for h in hues))

    def test_colour_change_only_replaces_the_frame(self) -> None:
        """The timeline is shared, which keeps updates small."""
        self.assertEqual(_shown(effects.GREEN)[1:], _shown(effects.RED)[1:])

    def _levels(self, interval: float | None, lead: float, times: tuple[float, ...]) -> list[int]:
        return [
            _build(
                "Rowing Rhythm", settings=RowingSettings(rhythm_lead=lead), power=300,
                seconds_since_stroke=t, stroke_interval=interval,
            )[0][2]
            for t in times
        ]

    def test_rhythm_reacts_while_the_interval_is_unknown(self) -> None:
        self.assertEqual(self._levels(None, 0.6, (0, 0.4, 0.7, 1, 5)), [255, 115, 51, 20, 20])

    def test_rhythm_flashes_ahead_of_the_next_stroke_only_once(self) -> None:
        # Interval 2.5 s, lead 0.6 s: swell from 1.7 s, flash at 1.9 s.
        self.assertEqual(
            self._levels(2.5, 0.6, (1.6, 1.8, 1.95, 2.3, 2.6, 3, 4.45)),
            [20, 115, 255, 115, 51, 20, 20],
        )
        # The report that follows continues the fade instead of flashing again.
        self.assertEqual(self._levels(2.5, 0.6, (0, 0.35)), [51, 20])

    def test_consistency_compares_with_previous_strokes(self) -> None:
        for latest, expected in ((105, "GREEN"), (120, "RED"), (80, "BLUE")):
            with self.subTest(latest=latest):
                commands = _build("Rowing Consistency", peak_forces=(90, 110, latest))
                self.assertEqual(commands, _shown(getattr(effects, expected)))
        self.assertEqual(_build("Rowing Consistency"), _shown(effects.GREEN))
