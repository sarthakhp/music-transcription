"""Process an existing song again with different settings.

The result is a NEW song built from the old one's audio, so the two can be
compared; the original is never touched. The audio is the file the song was
first processed from, or its saved mp3 copy. A song that only exists in the
cloud is pulled down first.
"""

import shutil
from pathlib import Path

from sqlalchemy.orm import Session

from api.config import settings
from api.database.models import AudioType, Job
from api.services import cloud_library
from api.services.job_manager import JobManager
from api.utils.logging import get_logger
from src.audio_io import normalize_audio_format

logger = get_logger("reprocess")

_TYPE_LABELS = {
    AudioType.MIXED.value: "Song",
    AudioType.VOCALS.value: "Voice only",
    AudioType.INSTRUMENTAL.value: "Music only",
}


class ReprocessError(Exception):
    """The original audio is no longer available to process again."""


def reprocess_label(audio_type: str, instruments: str | None) -> str:
    """Short description of the settings, e.g. "Music only: flutes, organ"."""
    label = _TYPE_LABELS.get(audio_type, audio_type)
    if instruments:
        label += ": " + ", ".join(name.replace("_", " ") for name in instruments.split(","))
    return label


def _source_audio(db: Session, source_job_id: str) -> tuple[Path, Job]:
    """The song and a file holding its audio, pulling it from the cloud if the
    song is not on this machine. Raises JobNotFoundException if it is nowhere."""
    source = db.query(Job).filter(Job.id == source_job_id).first()
    if source is None:
        source = cloud_library.import_cloud_job(db, source_job_id)
    for candidate in (source.input_file_path, source.original_mp3_path):
        if candidate and Path(candidate).exists():
            return Path(candidate), source
    raise ReprocessError(f"The audio of song {source_job_id} is no longer available")


def create_reprocess_job(
    db: Session, source_job_id: str, audio_type: str, instruments: str | None
) -> tuple[Job, Path]:
    """Create the new song and put its input audio in place. The caller submits
    it to the task queue. Returns the job and the path of its input file."""
    audio, source = _source_audio(db, source_job_id)
    base_name = source.display_name or source.video_title or source.input_filename

    job = JobManager.create_job(
        db=db,
        input_filename=source.input_filename,
        file_size=0,
        source_type=source.source_type or "file",
        source_url=source.source_url,
        video_title=source.video_title,
        separation_model=source.separation_model,
        audio_type=audio_type,
        instruments=instruments,
    )
    job.display_name = f"{base_name} ({reprocess_label(audio_type, instruments)})"[:255]
    db.commit()

    destination = settings.get_job_storage_path(job.id) / "input" / audio.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(audio, destination)
    destination = normalize_audio_format(destination)
    job.file_size = destination.stat().st_size
    db.commit()
    JobManager.update_file_paths(db, job.id, input_file_path=str(destination))

    logger.info(f"Reprocessing {source_job_id} as {job.id}: {job.display_name}")
    return job, destination
