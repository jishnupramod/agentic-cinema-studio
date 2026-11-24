"""Render-time estimation for shot lists."""

from __future__ import annotations

from dataclasses import dataclass

from filmkit.models import RenderMinutes


@dataclass
class Estimate:
    """Render time estimate for a shot list.

    Attributes:
        shots: Number of shots in the list.
        screen_s: Total screen time in seconds (sum of all shot durations).
        render_min: Estimated total render time in minutes.
    """

    shots: int
    screen_s: float
    render_min: float


def video_minutes(duration: float, table: dict[int, float]) -> float:
    """Look up video render time for a given duration.

    Handles lookup by key with interpolation, extrapolation, and scaling:
    - Exact key: return the corresponding value
    - Between keys: linear interpolation
    - Below smallest key: scale proportionally (value * duration / key)
    - Above largest key: extrapolate using the slope of the last two keys
    - Single key: scale proportionally

    Args:
        duration: Duration in seconds.
        table: Mapping from duration (seconds) to render time (minutes).

    Returns:
        Estimated render time in minutes.
    """
    sorted_keys = sorted(table.keys())

    # Exact match
    if duration in table:
        return table[duration]

    # Single key - scale proportionally
    if len(sorted_keys) == 1:
        key = sorted_keys[0]
        return table[key] * duration / key

    # Below smallest key - scale proportionally
    if duration < sorted_keys[0]:
        key = sorted_keys[0]
        return table[key] * duration / key

    # Above largest key - extrapolate with last slope
    if duration > sorted_keys[-1]:
        k1, k2 = sorted_keys[-2], sorted_keys[-1]
        v1, v2 = table[k1], table[k2]
        slope = (v2 - v1) / (k2 - k1)
        return v2 + slope * (duration - k2)

    # Between two keys - linear interpolation
    for i in range(len(sorted_keys) - 1):
        k1, k2 = sorted_keys[i], sorted_keys[i + 1]
        if k1 < duration < k2:
            v1, v2 = table[k1], table[k2]
            frac = (duration - k1) / (k2 - k1)
            return v1 + frac * (v2 - v1)

    # All cases handled above
    raise AssertionError("unreachable")


def estimate(durations: list[float], minutes: RenderMinutes) -> Estimate:
    """Estimate render time for a list of shot durations.

    Args:
        durations: List of shot durations in seconds.
        minutes: RenderMinutes configuration with keyframe and video render times.

    Returns:
        Estimate with shot count, total screen time, and total render time.
    """
    shots = len(durations)
    screen_s = sum(durations)
    render_min = sum(minutes.keyframe + video_minutes(d, minutes.video) for d in durations)

    return Estimate(shots=shots, screen_s=screen_s, render_min=render_min)


def fmt_minutes(m: float) -> str:
    """Format render time in minutes to a human-readable string.

    Rules:
    - 0 minutes: "0 min"
    - Greater than 0: rounds to nearest minute (minimum 1), then formats
    - Less than 60 minutes: "<minutes> min"
    - 60+ minutes: "<hours> h <MM> min" with two-digit minutes

    Args:
        m: Time in minutes.

    Returns:
        Formatted time string.
    """
    if m == 0:
        return "0 min"

    total = max(1, round(m))
    hours, mins = divmod(total, 60)

    if hours == 0:
        return f"{total} min"
    else:
        return f"{hours} h {mins:02d} min"
