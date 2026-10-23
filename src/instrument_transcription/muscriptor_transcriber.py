"""Instrument notes from MuScriptor, run as a separate program.

MuScriptor needs newer libraries than the rest of the pipeline, so it lives in
its own Python environment and is called as a subprocess: nothing it installs
can disturb separation or pitch tracking. Its output is a list of start/end
note events, each tagged with an instrument group.
"""

import json
import logging
import subprocess
import tempfile
from pathlib import Path

from .models import InstrumentNoteEvent, InstrumentTrack, InstrumentTranscriptionResult
from .muscriptor_instruments import BASS_INSTRUMENTS, MUSIC_INSTRUMENTS

logger = logging.getLogger(__name__)

# MuScriptor does not report loudness or confidence per note.
_DEFAULT_VELOCITY = 100
_DEFAULT_CONFIDENCE = 1.0


class MuscriptorTranscriber:
    def __init__(self, python: Path, model: Path, timeout_seconds: int = 3600):
        self.python = Path(python)
        self.model = Path(model)
        self.timeout_seconds = timeout_seconds

    def transcribe(
        self, audio_path: str | Path, instruments: list[str] | None = None
    ) -> InstrumentTranscriptionResult:
        """Notes for [audio_path], looking only for [instruments] (every musical
        instrument when none are given)."""
        wanted = list(instruments) if instruments else list(MUSIC_INSTRUMENTS)
        logger.info(f"MuScriptor on {audio_path} looking for: {', '.join(wanted)}")

        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "notes.json"
            command = [
                str(self.python), "-m", "muscriptor", "transcribe", str(audio_path),
                "--model", str(self.model),
                "--format", "json", "--output", str(output),
                "--instruments", ",".join(wanted),
                "--detect-tempo", "false",  # our own tempo estimator is used
                "--device", "auto",
            ]
            completed = subprocess.run(
                command, capture_output=True, text=True, timeout=self.timeout_seconds
            )
            if completed.returncode != 0:
                tail = (completed.stderr or completed.stdout)[-800:]
                raise RuntimeError(f"MuScriptor failed (exit {completed.returncode}): {tail}")
            events = json.loads(output.read_text())

        result = events_to_result(events)
        logger.info(f"MuScriptor found {result.total_notes} notes in {len(result.tracks)} layer(s)")
        return result


def events_to_result(events: list[dict]) -> InstrumentTranscriptionResult:
    """Pair MuScriptor's start/end events into notes and sort them into the
    viewer's two layers: "bass" for bass instruments, "other" for the rest.
    Drums and voice are skipped, and a note that never ended is dropped."""
    starts: dict[int, dict] = {}
    notes: dict[str, list[InstrumentNoteEvent]] = {"bass": [], "other": []}

    for event in events:
        if event.get("type") == "start":
            starts[event["index"]] = event
            continue
        start = starts.pop(event.get("start_event_index"), None)
        if start is None:
            continue
        instrument = start.get("instrument") or ""
        if instrument in ("drums", "voice"):
            continue
        layer = "bass" if instrument in BASS_INSTRUMENTS else "other"
        notes[layer].append(
            InstrumentNoteEvent(
                onset=start["start_time"],
                offset=event["end_time"],
                pitch=start["pitch"],
                velocity=_DEFAULT_VELOCITY,
                instrument=layer,
                confidence=_DEFAULT_CONFIDENCE,
                source_instrument=instrument,
            )
        )

    result = InstrumentTranscriptionResult()
    for layer, layer_notes in notes.items():
        if not layer_notes:
            continue
        layer_notes.sort(key=lambda n: (n.onset, n.pitch))
        result.tracks[layer] = InstrumentTrack(
            instrument=layer,
            notes=layer_notes,
            duration=max(n.offset for n in layer_notes),
        )
    result.duration = max((t.duration for t in result.tracks.values()), default=0.0)
    return result
