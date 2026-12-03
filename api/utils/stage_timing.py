"""Per-stage wall-clock timings stored on a job.

Shape: {stage: {"start": epoch_seconds, "seconds": float | None}}.
`seconds` is None while the stage is running. Kept after the job ends so
durations can later be used to estimate how long future songs will take.
"""
import time
from typing import Optional


def _copy(timings: Optional[dict]) -> dict:
    return {k: dict(v) for k, v in (timings or {}).items()}


def close(timings: Optional[dict]) -> dict:
    """Finish every stage that is still running."""
    out = _copy(timings)
    now = time.time()
    for entry in out.values():
        if entry.get("seconds") is None:
            entry["seconds"] = round(now - entry["start"], 2)
    return out


def enter(timings: Optional[dict], stage: str) -> dict:
    """Close running stages and start `stage`."""
    out = close(timings)
    out[stage] = {"start": time.time(), "seconds": None}
    return out
