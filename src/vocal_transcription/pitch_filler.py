import logging

import numpy as np

from .models import PitchFrame

logger = logging.getLogger(__name__)

# The range a recording's pitches normally span, taken from the frames CREPE was
# sure about and widened a little (it is a guide for octaves, not a hard limit).
_BELOW_SEMITONES = 3.0
_ABOVE_SEMITONES = 7.0
_RANGE_PERCENTILES = (5, 95)
# With fewer confident frames than this the recording's range is unknown.
_MIN_ANCHOR_FRAMES = 30
# Shorter stretches are breath or noise, not notes (frames are 10 ms apart).
_MIN_FILL_FRAMES = 5


class PitchFiller:
    """Fills frames CREPE dropped using backup trackers' pitch.

    CREPE sometimes loses a steady instrument tone entirely, leaving seconds of
    silence in the graph. For each such frame the first backup track (listed
    best first) that heard a pitch there is used, then:

    - The note is kept but moved by whole octaves to sit near the pitch range of
      the confident frames. A backup tracker may name the right note in another
      octave; that is fine, and this keeps the graph continuous.
    - A filled stretch must last at least [_MIN_FILL_FRAMES], or it is dropped
      as noise.

    Frames CREPE was confident about are never changed. Filled frames keep the
    backup's own confidence, so the viewer's confidence slider can hide them.
    """

    def __init__(self, fallback_range_midi: tuple[float, float]):
        self._fallback_range = fallback_range_midi

    def fill(self, frames: list[PitchFrame], backups: list[list[PitchFrame]]) -> list[PitchFrame]:
        low, high = self._trusted_range(frames)
        candidates: dict[int, tuple[PitchFrame, float]] = {}
        for i, frame in enumerate(frames):
            if frame.is_voiced:
                continue
            for track in backups:
                if i < len(track) and track[i].is_voiced:
                    candidates[i] = (track[i], self._into_range(track[i].midi_pitch, low, high))
                    break

        filled = 0
        for run in self._runs(sorted(candidates)):
            if len(run) < _MIN_FILL_FRAMES:
                continue
            for i in run:
                source, midi = candidates[i]
                frames[i].midi_pitch = midi
                frames[i].frequency = 440.0 * 2 ** ((midi - 69) / 12)
                frames[i].confidence = source.confidence
            filled += len(run)

        logger.info(
            f"Backup trackers filled {filled} frames "
            f"(reference range MIDI {low:.1f}-{high:.1f})"
        )
        return frames

    def _trusted_range(self, frames: list[PitchFrame]) -> tuple[float, float]:
        anchors = [f.midi_pitch for f in frames if f.is_voiced]
        if len(anchors) < _MIN_ANCHOR_FRAMES:
            return self._fallback_range
        low, high = np.percentile(anchors, _RANGE_PERCENTILES)
        return float(low) - _BELOW_SEMITONES, float(high) + _ABOVE_SEMITONES

    @staticmethod
    def _into_range(midi: float, low: float, high: float) -> float:
        """The same note, moved by whole octaves to the one nearest the range's middle."""
        if low <= midi <= high:
            return midi
        return midi + 12 * round(((low + high) / 2 - midi) / 12)

    @staticmethod
    def _runs(indices: list[int]) -> list[list[int]]:
        runs: list[list[int]] = []
        for i in indices:
            if runs and i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])
        return runs
