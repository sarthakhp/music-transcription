import logging

import numpy as np

from .models import PitchFrame

logger = logging.getLogger(__name__)

# A fill is only trusted inside the pitch range the confident frames use,
# widened a little: a flute never drops far below its lowest confident note.
_BELOW_SEMITONES = 3.0
_ABOVE_SEMITONES = 7.0
_RANGE_PERCENTILES = (5, 95)
# With fewer confident frames than this the recording's range is unknown.
_MIN_ANCHOR_FRAMES = 30
# Shorter stretches are breath or noise, not notes (frames are 10 ms apart).
_MIN_FILL_FRAMES = 5


class PitchFiller:
    """Fills frames CREPE dropped using a backup tracker's (pYIN) pitch.

    CREPE sometimes loses a steady instrument tone entirely, leaving seconds of
    silence in the graph. A backup frame is used only when all of these hold:
    CREPE has no pitch there, the backup does, the pitch lies in the range the
    confident frames use, and the stretch lasts at least [_MIN_FILL_FRAMES].
    Filled frames keep the backup's own confidence, so the viewer's confidence
    slider can still hide them. Frames CREPE was confident about are never changed.
    """

    def __init__(self, fallback_range_midi: tuple[float, float]):
        self._fallback_range = fallback_range_midi

    def fill(self, frames: list[PitchFrame], backup: list[PitchFrame]) -> list[PitchFrame]:
        low, high = self._trusted_range(frames)
        candidates = [
            i for i, (frame, other) in enumerate(zip(frames, backup))
            if not frame.is_voiced and other.is_voiced and low <= other.midi_pitch <= high
        ]

        filled = 0
        for run in self._runs(candidates):
            if len(run) < _MIN_FILL_FRAMES:
                continue
            for i in run:
                frames[i].frequency = backup[i].frequency
                frames[i].midi_pitch = backup[i].midi_pitch
                frames[i].confidence = backup[i].confidence
            filled += len(run)

        logger.info(
            f"Backup tracker filled {filled} frames "
            f"(trusted range MIDI {low:.1f}-{high:.1f})"
        )
        return frames

    def _trusted_range(self, frames: list[PitchFrame]) -> tuple[float, float]:
        anchors = [f.midi_pitch for f in frames if f.is_voiced]
        if len(anchors) < _MIN_ANCHOR_FRAMES:
            return self._fallback_range
        low, high = np.percentile(anchors, _RANGE_PERCENTILES)
        return float(low) - _BELOW_SEMITONES, float(high) + _ABOVE_SEMITONES

    @staticmethod
    def _runs(indices: list[int]) -> list[list[int]]:
        runs: list[list[int]] = []
        for i in indices:
            if runs and i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])
        return runs
