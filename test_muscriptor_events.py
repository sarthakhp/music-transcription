from src.instrument_transcription.muscriptor_instruments import (
    ALL_INSTRUMENTS, MUSIC_INSTRUMENTS, format_instruments, parse_instruments,
)
from src.instrument_transcription.muscriptor_transcriber import events_to_result


def start(index, pitch, time, instrument):
    return {"type": "start", "pitch": pitch, "start_time": time, "index": index, "instrument": instrument}


def end(index, time):
    return {"type": "end", "end_time": time, "start_event_index": index}


def test_notes_are_paired_and_sorted_into_bass_and_other_layers():
    result = events_to_result([
        start(0, 62, 0.5, "acoustic_guitar"), start(1, 40, 0.5, "electric_bass"),
        end(1, 1.0), end(0, 0.9), start(2, 70, 0.2, "flutes"), end(2, 0.4),
    ])
    assert set(result.tracks) == {"bass", "other"}
    assert [(n.pitch, n.source_instrument) for n in result.tracks["bass"].notes] == [(40, "electric_bass")]
    assert [n.pitch for n in result.tracks["other"].notes] == [70, 62]  # by onset
    assert result.duration == 1.0


def test_drums_voice_and_unfinished_notes_are_left_out():
    result = events_to_result([
        start(0, 36, 0.1, "drums"), end(0, 0.2),
        start(1, 60, 0.1, "voice"), end(1, 0.5),
        start(2, 64, 0.1, "organ"),  # never ends
    ])
    assert result.tracks == {} and result.duration == 0.0


def test_parse_keeps_valid_names_in_catalogue_order_without_duplicates():
    assert parse_instruments("flutes, organ,flutes,nonsense") == ["organ", "flutes"]
    assert parse_instruments(["electric_bass", "voice", "drums"]) == ["electric_bass"]  # not offered here
    assert parse_instruments(None) == [] and parse_instruments("") == []


def test_auto_mode_searches_every_musical_instrument():
    assert "voice" not in MUSIC_INSTRUMENTS and "drums" not in MUSIC_INSTRUMENTS
    assert set(MUSIC_INSTRUMENTS) | {"voice", "drums"} == set(ALL_INSTRUMENTS)
    assert format_instruments([]) is None and format_instruments(["organ", "flutes"]) == "organ,flutes"


def test_muscriptor_is_only_enabled_when_both_files_exist(tmp_path, monkeypatch):
    from api.config import Settings

    monkeypatch.setenv("MT_DATA_DIR", str(tmp_path))
    assert Settings().muscriptor_enabled is False  # nothing installed yet

    python = tmp_path / "muscriptor" / "venv" / "bin" / "python"
    model = tmp_path / "models" / "muscriptor" / "medium" / "model.safetensors"
    python.parent.mkdir(parents=True)
    python.write_text("")
    assert Settings().muscriptor_enabled is False  # environment but no weights

    model.parent.mkdir(parents=True)
    model.write_text("")
    assert Settings().muscriptor_enabled is True


def test_no_instrument_choice_leaves_the_flag_out():
    from pathlib import Path

    from src.instrument_transcription.muscriptor_transcriber import MuscriptorTranscriber

    transcriber = MuscriptorTranscriber(Path("py"), Path("model.safetensors"))
    none_chosen = transcriber.build_command("a.mp3", Path("out.json"), [])
    assert "--instruments" not in none_chosen
    chosen = transcriber.build_command("a.mp3", Path("out.json"), ["flutes", "organ"])
    assert chosen[chosen.index("--instruments") + 1] == "flutes,organ"
