"""Small, dependency-free helpers for the SmartRow text protocol."""

from __future__ import annotations

FRAME_LENGTH = 16
CHECKSUM_OFFSET = 14
MAX_PARTIAL_FRAME_BYTES = 128


class FrameAssembler:
    """Reassemble CR-delimited SmartRow frames from BLE fragments."""

    def __init__(self) -> None:
        self._buffer = b""

    def feed(self, data: bytes) -> list[bytes]:
        """Return the frames completed by this fragment.

        An empty frame is the device's bare-CR heartbeat acknowledgement. An
        unterminated remainder is dropped once it exceeds the buffer limit.
        """
        *frames, remainder = (self._buffer + data).split(b"\r")
        self._buffer = remainder if len(remainder) <= MAX_PARTIAL_FRAME_BYTES else b""
        return frames


class ForceCurveAssembler:
    """Combine the x, y, and z fragments of one stroke-force curve."""

    def __init__(self) -> None:
        self._segments: dict[str, list[int]] = {}

    def add(self, segment: str, points: list[int]) -> list[int] | None:
        """Store a fragment; return the 24-point curve when ``z`` completes it.

        Emitting only on the final fragment avoids publishing curves that mix
        the start of one stroke with the end of the previous one.
        """
        self._segments[segment] = points
        if segment != "z" or len(self._segments) != 3:
            return None
        return [point for key in "xyz" for point in self._segments[key]]


def _checksum(subject: str) -> str:
    """Return the two-digit additive checksum used by SmartRow messages."""
    return f"{sum(map(ord, subject)) & 0xFF:02X}"


def _is_valid_frame(frame: str) -> bool:
    return (
        len(frame) == FRAME_LENGTH
        and _checksum(frame[:CHECKSUM_OFFSET]) == frame[CHECKSUM_OFFSET:]
    )


def key_for_challenge(message: str) -> str | None:
    """Return the observed key-lock response for a validated challenge."""
    challenge = message.strip()
    if not _is_valid_frame(challenge):
        return None

    try:
        value = int(challenge[10:CHECKSUM_OFFSET], 16)
    except ValueError:
        return None
    return f"{value * 17923 // 256:06X}"[2:].lower()


def decode_frame(frame: str) -> dict[str, float | int] | None:
    """Decode the metrics of one frame, or return None if it is not usable."""
    if not _is_valid_frame(frame):
        return None
    payload = frame[6:CHECKSUM_OFFSET]

    def number(start: int, end: int) -> int:
        return int(payload[start:end].strip() or "0")

    try:
        match frame[0]:
            case "a":
                return {
                    "elapsed_time": number(0, 1) * 3600 + number(1, 3) * 60 + number(3, 5)
                }
            case "b":
                return {
                    "work_per_stroke": number(0, 5) / 10,
                    "stroke_time": number(5, 8) / 100,
                }
            case "c":
                return {"power": number(0, 3), "average_power": number(3, 8) / 10}
            case "d":
                return {"stroke_rate": number(0, 3) / 10, "stroke_count": number(3, 7)}
            case "e":
                return {
                    "split_time": number(0, 1) * 60 + number(1, 3),
                    "average_split_time": number(3, 4) * 60 + number(4, 6),
                }
    except ValueError:
        # The additive checksum is weak, so digits still need checking.
        return None
    return None


def decode_curve_frame(frame: str) -> tuple[str, list[int]] | None:
    """Decode one of the three eight-point SmartRow force-curve fragments."""
    if not _is_valid_frame(frame) or frame[0] not in "xyz":
        return None
    return frame[0], [(ord(point) - 33) * 16 for point in frame[6:CHECKSUM_OFFSET]]
