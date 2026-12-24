"""Dependency-free LightRing effects driven by live SmartRow telemetry.

The ring shines through moving water, which blurs individual LEDs. Every effect
therefore shows one colour on the whole ring and changes it in bold steps.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .effects import scaled_color

Color = tuple[int, int, int]

BLUE: Color = (0, 0, 255)
CYAN: Color = (0, 255, 255)
GREEN: Color = (0, 255, 0)
YELLOW: Color = (255, 160, 0)
RED: Color = (255, 0, 0)
IDLE_COLOR: Color = (0, 16, 48)

DEFAULT_FULL_SCALE_POWER_WATTS = 200
# Each zone below full scale covers an equal share; red starts at full scale.
POWER_ZONES = (BLUE, CYAN, GREEN, YELLOW, RED)

# Seconds since the stroke, and the brightness shown until then.
BEAT_FADE = ((0.3, 1.0), (0.6, 0.45), (0.9, 0.2))
BEAT_REST_LEVEL = 0.08

CONSISTENCY_TOLERANCE = 0.1
CONSISTENCY_STROKES = 5


@dataclass(frozen=True)
class RowingData:
    """The telemetry used by live effects; the default means not rowing."""

    active: bool = False
    power: float = 0
    seconds_since_stroke: float = 0
    # Peak force of recent strokes, oldest first.
    peak_forces: tuple[int, ...] = ()


RowingEffectBuilder = Callable[[RowingData, int], Color]


def rowing_effect_names() -> tuple[str, ...]:
    """Return live effect names in the order presented by Home Assistant."""
    return tuple(ROWING_EFFECT_BUILDERS)


def build_rowing_effect(
    name: str,
    data: RowingData,
    brightness: int,
    full_scale_power: int = DEFAULT_FULL_SCALE_POWER_WATTS,
) -> Color:
    """Return the colour of the whole ring for the current data.

    ``full_scale_power`` is the power in watts at which the ring turns red.
    """
    color = (
        ROWING_EFFECT_BUILDERS[name](data, full_scale_power)
        if data.active
        else IDLE_COLOR
    )
    return scaled_color(color, brightness)


def _power(data: RowingData, full_scale_power: int) -> Color:
    """Show the power zone."""
    zones_below_full_scale = len(POWER_ZONES) - 1
    zone = int(max(data.power, 0) * zones_below_full_scale / full_scale_power)
    return POWER_ZONES[min(zone, zones_below_full_scale)]


def _rhythm(data: RowingData, full_scale_power: int) -> Color:
    """Flash the power zone on every stroke, then fade until the next one."""
    level = next(
        (level for until, level in BEAT_FADE if data.seconds_since_stroke < until),
        BEAT_REST_LEVEL,
    )
    return scaled_color(_power(data, full_scale_power), round(level * 255))


def _consistency(data: RowingData, _: int) -> Color:
    """Compare the latest stroke's peak force with the strokes before it."""
    if len(data.peak_forces) < 2:
        return GREEN
    *previous, latest = data.peak_forces
    average = sum(previous) / len(previous)
    if latest > average * (1 + CONSISTENCY_TOLERANCE):
        return RED
    if latest < average * (1 - CONSISTENCY_TOLERANCE):
        return BLUE
    return GREEN


ROWING_EFFECT_BUILDERS: dict[str, RowingEffectBuilder] = {
    "Rowing Power": _power,
    "Rowing Rhythm": _rhythm,
    "Rowing Consistency": _consistency,
}
