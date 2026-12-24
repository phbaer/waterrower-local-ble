"""Dependency-free LightRing effects driven by live SmartRow telemetry.

Each builder is a pure function from rowing data to protocol commands. Inputs
are quantised so that the commands, and therefore BLE traffic, change only when
the visible result changes noticeably.
"""

from __future__ import annotations

from collections.abc import Callable
import colorsys
from dataclasses import dataclass

from .effects import NATIVE_FRAME_ID, STILL_ANIMATION_ID, breathing_gain, scaled_color
from .protocol import (
    LED_COUNT,
    TimelineFrame,
    pixel_frame_command,
    start_frame_command,
    still_image_commands,
    timeline_commands,
)

Color = tuple[int, int, int]

DEFAULT_FULL_SCALE_POWER_WATTS = 250
POWER_BAND_WATTS = 25
# Pulsing to fully dark looks like flicker.
MIN_RHYTHM_GAIN = 64
STROKE_RATE_STEP = 2
MIN_STROKE_RATE = 10
MAX_STROKE_RATE = 60
RHYTHM_ANIMATION_ID = 6
IDLE_COLOR: Color = (0, 8, 24)


@dataclass(frozen=True)
class RowingData:
    """The telemetry used by live effects; the default means not rowing."""

    active: bool = False
    power: float = 0
    stroke_rate: float = 0
    force_curve: tuple[int, ...] = ()


RowingEffectBuilder = Callable[[RowingData, int, int], tuple[bytes, ...]]


# Updating a moving animation restarts it, so limit how often that is visible.
MIN_UPDATE_SECONDS = {"Rowing Rhythm": 10}


def rowing_effect_names() -> tuple[str, ...]:
    """Return live effect names in the order presented by Home Assistant."""
    return tuple(ROWING_EFFECT_BUILDERS)


def build_rowing_effect(
    name: str,
    data: RowingData,
    brightness: int,
    full_scale_power: int = DEFAULT_FULL_SCALE_POWER_WATTS,
) -> tuple[bytes, ...]:
    """Return the commands that display the effect for the current data.

    ``full_scale_power`` is the power in watts shown as a full, red scale.
    """
    if not data.active:
        return _static_frame([IDLE_COLOR] * LED_COUNT, brightness)
    return ROWING_EFFECT_BUILDERS[name](data, brightness, full_scale_power)


def _power_gauge(
    data: RowingData, brightness: int, full_scale_power: int
) -> tuple[bytes, ...]:
    """Fill the ring in proportion to power, from blue through green to red."""
    lit = round(_fraction(data.power / full_scale_power) * LED_COUNT)
    return _static_frame(
        [
            _heat_color(index / (LED_COUNT - 1)) if index < lit else (0, 0, 0)
            for index in range(LED_COUNT)
        ],
        brightness,
    )


def _force_curve(data: RowingData, brightness: int, _: int) -> tuple[bytes, ...]:
    """Draw the latest stroke's force profile once around the ring."""
    points = data.force_curve
    peak = max(points, default=0)
    if peak <= 0:
        return _static_frame([IDLE_COLOR] * LED_COUNT, brightness)
    pixels = []
    for index in range(LED_COUNT):
        force = _fraction(points[index * len(points) // LED_COUNT] / peak)
        pixels.append(scaled_color(_heat_color(force), round(force * 255)))
    return _static_frame(pixels, brightness)


def _rhythm(
    data: RowingData, brightness: int, full_scale_power: int
) -> tuple[bytes, ...]:
    """Pulse once per stroke in a colour that follows power."""
    rate = round(data.stroke_rate / STROKE_RATE_STEP) * STROKE_RATE_STEP
    rate = min(max(rate, MIN_STROKE_RATE), MAX_STROKE_RATE)
    band = round(data.power / POWER_BAND_WATTS) * POWER_BAND_WATTS
    color = scaled_color(_heat_color(band / full_scale_power), brightness)
    duration_ms = round(60_000 / rate / LED_COUNT)
    timeline = [
        TimelineFrame(duration_ms, NATIVE_FRAME_ID, 0, gain, gain, gain)
        for gain in map(_rhythm_gain, range(LED_COUNT))
    ]
    return (
        pixel_frame_command(NATIVE_FRAME_ID, [color] * LED_COUNT),
        *timeline_commands(RHYTHM_ANIMATION_ID, timeline),
        start_frame_command(RHYTHM_ANIMATION_ID),
    )


def _rhythm_gain(index: int) -> int:
    return MIN_RHYTHM_GAIN + breathing_gain(index) * (255 - MIN_RHYTHM_GAIN) // 255


ROWING_EFFECT_BUILDERS: dict[str, RowingEffectBuilder] = {
    "Rowing Power": _power_gauge,
    "Rowing Force Curve": _force_curve,
    "Rowing Rhythm": _rhythm,
}


def _static_frame(pixels: list[Color], brightness: int) -> tuple[bytes, ...]:
    scaled = [scaled_color(pixel, brightness) for pixel in pixels]
    return still_image_commands(STILL_ANIMATION_ID, NATIVE_FRAME_ID, scaled)


def _fraction(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _heat_color(intensity: float) -> Color:
    """Map 0 through 1 to blue, cyan, green, yellow, and red."""
    hue = (1 - _fraction(intensity)) * 2 / 3
    red, green, blue = colorsys.hsv_to_rgb(hue, 1, 1)
    return round(red * 255), round(green * 255), round(blue * 255)
