"""Notices jobs that have stopped making progress, or whose worker process died.

A job's progress (stage and percentages) normally changes every few seconds. If
it stays exactly the same for [stall_seconds] the job is considered stuck. The
watchdog only decides; the task queue does the killing and the failing.
"""

import time
from typing import Callable, Dict, Optional, Tuple

Signature = Tuple[object, ...]


class StallTracker:
    def __init__(self, stall_seconds: float, clock: Callable[[], float] = time.monotonic):
        self._stall_seconds = stall_seconds
        self._clock = clock
        self._seen: Dict[str, Tuple[Signature, float]] = {}

    def is_stalled(self, job_id: str, signature: Signature) -> bool:
        """Record the job's current progress; true once it has not changed for too long."""
        now = self._clock()
        previous = self._seen.get(job_id)
        if previous is None or previous[0] != signature:
            self._seen[job_id] = (signature, now)
            return False
        return now - previous[1] >= self._stall_seconds

    def forget(self, job_id: str) -> None:
        self._seen.pop(job_id, None)


STALL_MESSAGE = (
    "Processing stopped making progress and was cancelled. "
    "Try again, or use a shorter clip."
)
CRASH_MESSAGE = "Processing stopped unexpectedly. Try again, or use a different file."


def progress_signature(job) -> Optional[Signature]:
    if job is None:
        return None
    return (job.status, job.stage, job.progress, job.stage_progress)
