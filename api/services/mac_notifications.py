"""macOS banners for songs this computer picks up from the phone queue.

Best effort and macOS only: on any other system, or if the banner fails, nothing
happens and the job is not affected.
"""

import platform
import subprocess

from api.utils.logging import get_logger

logger = get_logger("mac_notifications")


def _applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def notify_mac(title: str, message: str) -> None:
    if platform.system() != "Darwin":
        return
    script = f"display notification {_applescript_string(message[:200])} with title {_applescript_string(title)}"
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5, capture_output=True)
    except Exception as e:  # noqa: BLE001 - a banner must never affect a job
        logger.warning(f"Could not show Mac notification: {e}")
