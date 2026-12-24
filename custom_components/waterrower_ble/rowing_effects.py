"""Dependency-free LightRing effects driven by live SmartRow telemetry.

The ring shines through moving water, which blurs individual LEDs. Every effect
therefore shows one colour on the whole ring and changes it in bold steps. A
shimmer around that colour, played by the ring itself, keeps it from looking
static.
"""

from __future__ import annotations

from collections.abc import Callable
import colorsys
from dataclasses import dataclass
import math

from .effects import NATIVE_FRAME_ID, scaled_color
from .protocol import (
    LED_COUNT,
    TimelineFrame,
    pixel_frame_command,
    solid_color_command,
    start_frame_command,
    timeline_commands,
)

Color = tuple[int, int, int]

BLUE: Color = (0, 0, 255)
GREEN: Color = (0, 255, 0)
LIME: Color = (130, 255, 0)
YELLOW: Color = (255, 170, 0)
ORANGE: Color = (255, 70, 0)
RED: Color = (255, 0, 0)
IDLE_COLOR: Color = (0, 16, 48)

DEFAULT_FULL_SCALE_POWER_WATTS = 200
DEFAULT_RHYTHM_LEAD_SECONDS = 0.6
# Each zone below full scale covers an equal share; red starts at full scale.
POWER_ZONES = (GREEN, LIME, YELLOW, ORANGE, RED)

# Seconds since the stroke, and the brightness shown until then.
BEAT_FADE = ((0.3, 1.0), (0.6, 0.45), (0.9, 0.2))
BEAT_REST_LEVEL = 0.08
# Brightness while swelling towards a predicted stroke.
BEAT_RISE_SECONDS = 0.2
BEAT_RISE_LEVEL = 0.45

SHIMMER_ANIMATION_ID = 6
SHIMMER_STEP_MS = 75
# Small enough that neighbouring power zones stay distinct.
SHIMMER_HUE_SPREAD = 0.02
SHIMMER_MIN_VALUE = 0.45
SHIMMER_MIN_GAIN = 180

CONSISTENCY_TOLERANCE = 0.1
CONSISTENCY_STROKES = 5


@dataclass(frozen=True)
class RowingData:
    """The telemetry used by live effects; the default means not rowing."""

    active: bool = False
    power: float = 0
    seconds_since_stroke: float = 0
    # Typical time between recent strokes; None until it is known.
    stroke_interval: float | None = None
    # Peak force of recent strokes, oldest first.
    peak_forces: tuple[int, ...] = ()


@dataclass(frozen=True)
class RowingSettings:
    """User-configurable behaviour of the live effects."""

    # Power in watts at which the ring turns red.
    full_scale_power: int = DEFAULT_FULL_SCALE_POWER_WATTS
    # How long before the next expected stroke report Rowing Rhythm flashes.
    rhythm_lead: float = DEFAULT_RHYTHM_LEAD_SECONDS


RowingEffectBuilder = Callable[[RowingData, RowingSettings, int], tuple[bytes, ...]]


def rowing_effect_names() -> tuple[str, ...]:
    """Return live effect names in the order presented by Home Assistant."""
    return tuple(ROWING_EFFECT_BUILDERS)


def build_rowing_effect(
    name: str,
    data: RowingData,
    brightness: int,
    settings: RowingSettings = RowingSettings(),
) -> tuple[bytes, ...]:
    """Return the commands that display the effect for the current data."""
    if not data.active:
        return _shimmer(IDLE_COLOR, brightness)
    return ROWING_EFFECT_BUILDERS[name](data, settings, brightness)


def _power(
    data: RowingData, settings: RowingSettings, brightness: int
) -> tuple[bytes, ...]:
    """Show the power zone."""
    return _shimmer(_power_color(data, settings), brightness)


def _rhythm(
    data: RowingData, settings: RowingSettings, brightness: int
) -> tuple[bytes, ...]:
    """Flash the power zone on every stroke, then fade until the next one.

    This sends solid colours because they are the fastest command.
    """
    level = _beat_level(data, settings.rhythm_lead)
    color = scaled_color(_power_color(data, settings), round(level * 255))
    return (solid_color_command(*scaled_color(color, brightness)),)


def _consistency(
    data: RowingData, _: RowingSettings, brightness: int
) -> tuple[bytes, ...]:
    """Compare the latest stroke's peak force with the strokes before it."""
    return _shimmer(_consistency_color(data.peak_forces), brightness)


ROWING_EFFECT_BUILDERS: dict[str, RowingEffectBuilder] = {
    "Rowing Power": _power,
    "Rowing Rhythm": _rhythm,
    "Rowing Consistency": _consistency,
}


def _power_color(data: RowingData, settings: RowingSettings) -> Color:
    zones_below_full_scale = len(POWER_ZONES) - 1
    zone = int(max(data.power, 0) * zones_below_full_scale / settings.full_scale_power)
    return POWER_ZONES[min(zone, zones_below_full_scale)]


def _consistency_color(peak_forces: tuple[int, ...]) -> Color:
    if len(peak_forces) < 2:
        return GREEN
    *previous, latest = peak_forces
    average = sum(previous) / len(previous)
    if latest > average * (1 + CONSISTENCY_TOLERANCE):
        return RED
    if latest < average * (1 - CONSISTENCY_TOLERANCE):
        return BLUE
    return GREEN


def _beat_level(data: RowingData, lead: float) -> float:
    """Return the flash brightness, running ahead of stroke reports by ``lead``.

    Only the next stroke is predicted, so the flashing ends with the rowing.
    """
    since_flash = data.seconds_since_stroke
    if data.stroke_interval is not None:
        since_flash += min(lead, data.stroke_interval)
        until_next = data.stroke_interval - since_flash
        if until_next <= 0:
            since_flash = -until_next
        elif until_next < BEAT_RISE_SECONDS:
            return BEAT_RISE_LEVEL
    return next(
        (level for until, level in BEAT_FADE if since_flash < until), BEAT_REST_LEVEL
    )


def _shimmer(color: Color, brightness: int) -> tuple[bytes, ...]:
    """Return an aurora-like animation that stays close to one colour."""
    hue, saturation, value = colorsys.rgb_to_hsv(*(part / 255 for part in color))
    pixels = []
    timeline = []
    for index in range(LED_COUNT):
        # Whole numbers of waves keep both the ring and the loop seamless.
        phase = 2 * math.pi * index / LED_COUNT
        glow = (math.sin(phase * 3) + math.sin(phase * 5 + 1) + 2) / 4
        red, green, blue = colorsys.hsv_to_rgb(
            (hue + SHIMMER_HUE_SPREAD * math.sin(phase * 2)) % 1,
            saturation,
            value * (SHIMMER_MIN_VALUE + (1 - SHIMMER_MIN_VALUE) * glow),
        )
        pixels.append(
            scaled_color(
                (round(red * 255), round(green * 255), round(blue * 255)), brightness
            )
        )
        gain = round(
            SHIMMER_MIN_GAIN + (255 - SHIMMER_MIN_GAIN) * (math.sin(phase * 2) + 1) / 2
        )
        timeline.append(
            TimelineFrame(SHIMMER_STEP_MS, NATIVE_FRAME_ID, index, gain, gain, gain)
        )
    return (
        pixel_frame_command(NATIVE_FRAME_ID, pixels),
        *timeline_commands(SHIMMER_ANIMATION_ID, timeline),
        start_frame_command(SHIMMER_ANIMATION_ID),
    )
