"""Whole-machine CPU use without extra dependencies (uses `ps`)."""
import os
import subprocess
import threading
import time
from typing import Optional

_lock = threading.Lock()
_cached: Optional[float] = None
_cached_at = 0.0
_TTL_SECONDS = 2.0


def machine_percent() -> Optional[float]:
    """Sum of per-process CPU% divided by core count, capped at 100.

    Cached for a couple of seconds so several polling clients stay cheap.
    """
    global _cached, _cached_at
    with _lock:
        if time.time() - _cached_at < _TTL_SECONDS:
            return _cached
        try:
            out = subprocess.run(
                ["ps", "-A", "-o", "%cpu="],
                capture_output=True, text=True, timeout=3,
            ).stdout
            total = sum(float(x) for x in out.split())
            _cached = round(min(100.0, total / (os.cpu_count() or 1)), 1)
        except Exception:
            _cached = None
        _cached_at = time.time()
        return _cached
