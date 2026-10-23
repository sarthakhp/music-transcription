import numpy as np
import pytest
import soundfile as sf
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.config import settings
from api.database.models import Base, Job, JobStatus
from api.models.schemas import JobResponse
from api.services import reprocess
from api.services.reprocess import ReprocessError, create_reprocess_job, reprocess_label


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_path", tmp_path / "storage")
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def make_song(db, tmp_path, with_input=True, with_copy=False, display_name="My Song"):
    audio = tmp_path / "source.wav"
    sf.write(audio, np.zeros(4410), 44100)
    song = Job(
        id="source-job", status=JobStatus.COMPLETED, progress=100, input_filename="source.wav",
        file_size=1, audio_type="instrumental", display_name=display_name,
        input_file_path=str(audio) if with_input else str(tmp_path / "gone.wav"),
        original_mp3_path=str(audio) if with_copy else None,
    )
    db.add(song)
    db.commit()
    return song, audio


def test_label_describes_the_settings():
    assert reprocess_label("mixed", None) == "Song"
    assert reprocess_label("vocals", None) == "Voice only"
    assert reprocess_label("instrumental", "flutes,organ") == "Music only: flutes, organ"
    assert reprocess_label("instrumental", "acoustic_guitar") == "Music only: acoustic guitar"


def test_processing_again_makes_a_new_song_and_leaves_the_old_one_alone(db, tmp_path):
    song, audio = make_song(db, tmp_path)

    job, input_path = create_reprocess_job(db, "source-job", "mixed", None)

    assert job.id != "source-job"
    assert job.audio_type == "mixed" and job.instruments is None
    assert job.display_name == "My Song (Song)"
    assert input_path.exists() and input_path.parent == settings.get_job_storage_path(job.id) / "input"
    assert job.input_file_path == str(input_path)
    # the original song and its audio are untouched
    db.refresh(song)
    assert song.audio_type == "instrumental" and song.display_name == "My Song"
    assert audio.exists()


def test_the_chosen_instruments_are_kept_on_the_new_song(db, tmp_path):
    make_song(db, tmp_path)
    job, _ = create_reprocess_job(db, "source-job", "instrumental", "flutes,organ")
    assert job.instruments == "flutes,organ"
    assert job.display_name == "My Song (Music only: flutes, organ)"


def test_falls_back_to_the_saved_mp3_copy_when_the_input_is_gone(db, tmp_path):
    make_song(db, tmp_path, with_input=False, with_copy=True)
    _, input_path = create_reprocess_job(db, "source-job", "vocals", None)
    assert input_path.exists()


def test_says_so_when_the_audio_is_gone_everywhere(db, tmp_path):
    make_song(db, tmp_path, with_input=False, with_copy=False)
    with pytest.raises(ReprocessError):
        create_reprocess_job(db, "source-job", "mixed", None)


def test_the_list_response_turns_stored_text_into_a_list(db, tmp_path):
    song, _ = make_song(db, tmp_path)
    song.instruments = "flutes,organ"
    db.commit()
    assert JobResponse.model_validate(song).instruments == ["flutes", "organ"]
    song.instruments = None
    assert JobResponse.model_validate(song).instruments is None
