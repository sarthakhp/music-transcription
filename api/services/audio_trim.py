"""Cut a time range out of an audio file with ffmpeg."""

import subprocess
from pathlib import Path


def trim_audio(source: Path, start: float | None, end: float | None) -> Path:
    """Write the [start, end] seconds of [source] next to it and return the new path.

    Output is uncompressed WAV so trimming adds no further quality loss before
    the pipeline decodes it. With neither bound set, [source] is returned as is.
    """
    if start is None and end is None:
        return source

    trimmed = source.with_name(f"{source.stem}_trimmed.wav")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(source)]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if end is not None:
        cmd += ["-to", f"{end:.3f}"]
    cmd += ["-vn", "-c:a", "pcm_s16le", str(trimmed)]
    subprocess.run(cmd, check=True, capture_output=True)
    return trimmed
