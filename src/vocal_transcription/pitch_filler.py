import logging

from .models import PitchFrame

logger = logging.getLogger(__name__)

_OCTAVE_TOLERANCE_SEMITONES = 1.0


class PitchFiller:
    """Repairs CREPE's pitch track with a backup tracker's (pYIN) result.

    - A frame CREPE dropped but the backup heard is filled in, keeping the
      backup's own (honest) confidence so the viewer's confidence filter still
      applies.
    - A frame where both agree on the note but CREPE is whole octaves off takes
      the backup's pitch and keeps CREPE's confidence.
    """

    def fill(self, frames: list[PitchFrame], backup: list[PitchFrame]) -> list[PitchFrame]:
        filled = octaves = 0
        for frame, other in zip(frames, backup):
            if not other.is_voiced:
                continue
            if not frame.is_voiced:
                frame.frequency = other.frequency
                frame.midi_pitch = other.midi_pitch
                frame.confidence = other.confidence
                filled += 1
            elif self._is_octave_off(frame.midi_pitch, other.midi_pitch):
                frame.frequency = other.frequency
                frame.midi_pitch = other.midi_pitch
                octaves += 1

        logger.info(f"Backup tracker filled {filled} frames and fixed {octaves} octave errors")
        return frames

    @staticmethod
    def _is_octave_off(midi: float, backup_midi: float) -> bool:
        difference = midi - backup_midi
        octaves = round(difference / 12)
        return octaves != 0 and abs(difference - 12 * octaves) < _OCTAVE_TOLERANCE_SEMITONES
