"""Dependency-free estimate of when strokes happen.

SmartRow reports may arrive late by a varying amount, so their arrival times
alone give an uneven rhythm. The clock instead free-runs at the stroke rate
measured by the device and lets reports only correct its phase.
"""

from __future__ import annotations

# A report cannot precede its stroke, so an early one is strong evidence, while
# a late one is usually just delayed. Correcting late reports more weakly than
# this lets the clock drift when the reported stroke rate is slightly too high.
EARLY_CORRECTION = 0.3
LATE_CORRECTION = 0.1
# Reports may lag this much before the rower is assumed to have stopped.
MAX_REPORT_DELAY_SECONDS = 2.5


class StrokeClock:
    """Track the phase and period of the rowing rhythm."""

    def __init__(self) -> None:
        self._count: int | None = None
        self._reported_at = 0.0
        self._stroke_at = 0.0
        self._interval: float | None = None

    def report(self, now: float, count: int, strokes_per_minute: float) -> None:
        """Record a stroke count that just changed, with the current rate."""
        interval = 60 / strokes_per_minute if strokes_per_minute > 0 else None
        new_strokes = count - self._count if self._count is not None else 0
        if interval is None or self._is_paused(now) or new_strokes <= 0:
            self._stroke_at = now
        else:
            expected = self._stroke_at + new_strokes * interval
            error = now - expected
            if abs(error) > 2 * interval:
                self._stroke_at = now
            else:
                correction = EARLY_CORRECTION if error < 0 else LATE_CORRECTION
                self._stroke_at = expected + correction * error
        self._count = count
        self._reported_at = now
        self._interval = interval

    def read(self, now: float) -> tuple[float, float | None]:
        """Return the time since the latest known stroke, and the interval.

        The interval is None when the next stroke cannot be predicted.
        """
        interval = None if self._is_paused(now) else self._interval
        return now - self._stroke_at, interval

    def _is_paused(self, now: float) -> bool:
        return (
            self._interval is None
            or now - self._reported_at > self._interval + MAX_REPORT_DELAY_SECONDS
        )
