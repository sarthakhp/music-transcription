from src.vocal_transcription.models import PitchFrame
from src.vocal_transcription.pitch_filler import PitchFiller

FALLBACK = (36.0, 100.0)


def frame(i, midi=0.0, confidence=0.0):
    freq = 440.0 * 2 ** ((midi - 69) / 12) if midi else 0.0
    return PitchFrame(time=i * 0.01, frequency=freq, confidence=confidence, midi_pitch=midi)


def track(midis, confidence=0.9):
    return [frame(i, m, confidence if m else 0.0) for i, m in enumerate(midis)]


def anchored(gap_len, backup_midi=72.0, backup_len=None):
    """60 confident frames around 70, then a gap the backup hears at backup_midi."""
    frames = track([70.0] * 60 + [0.0] * gap_len)
    backup = track([0.0] * 60 + [backup_midi] * (backup_len or gap_len), confidence=0.4)
    return frames, backup


def test_fills_a_long_gap_inside_the_range():
    frames, backup = anchored(gap_len=30)
    PitchFiller(FALLBACK).fill(frames, [backup])
    assert all(f.is_voiced and f.midi_pitch == 72.0 for f in frames[60:])
    assert frames[60].confidence == 0.4  # keeps the backup's own confidence


def test_ignores_stretches_shorter_than_50ms():
    frames, backup = anchored(gap_len=30, backup_len=4)
    PitchFiller(FALLBACK).fill(frames, [backup])
    assert not any(f.is_voiced for f in frames[60:])


def test_moves_a_note_heard_in_another_octave_into_the_range():
    frames, backup = anchored(gap_len=30, backup_midi=45.0)  # A two octaves low
    PitchFiller(FALLBACK).fill(frames, [backup])
    assert all(f.midi_pitch == 69.0 for f in frames[60:])  # same note, near the others
    assert frames[60].frequency == 440.0


def test_the_first_backup_wins_and_the_next_fills_what_it_missed():
    frames = track([70.0] * 60 + [0.0] * 20)
    first = track([0.0] * 60 + [72.0] * 10 + [0.0] * 10, confidence=0.8)
    second = track([0.0] * 60 + [73.0] * 20, confidence=0.3)
    PitchFiller(FALLBACK).fill(frames, [first, second])
    assert [f.midi_pitch for f in frames[60:70]] == [72.0] * 10
    assert [f.midi_pitch for f in frames[70:]] == [73.0] * 10


def test_never_changes_confident_frames():
    frames, backup = anchored(gap_len=30)
    backup[10] = frame(10, 88.0, 0.9)  # disagrees with a confident frame
    PitchFiller(FALLBACK).fill(frames, [backup])
    assert frames[10].midi_pitch == 70.0


def test_uses_the_fallback_range_when_crepe_found_almost_nothing():
    frames = track([0.0] * 40)
    PitchFiller(FALLBACK).fill(frames, [track([72.0] * 40, confidence=0.4)])
    assert all(f.is_voiced and f.midi_pitch == 72.0 for f in frames)
