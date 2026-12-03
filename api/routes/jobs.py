import time
import json
import shutil
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session

from api.database.session import get_db
from api.database.models import AudioType, JobStatus, Job
from api.models.schemas import (
    JobResponse,
    JobListResponse,
    ReprocessRequest,
    JobStatusResponse,
    JobResultsResponse,
    RenameJobRequest,
    StemInfo,
    StemsListResponse,
    CancelJobResponse,
    DeleteJobResponse,
    FramesResponse,
    InstrumentsResponse,
    InstrumentTrackResponse,
    InstrumentNote,
    ChordsResponse,
    ProcessedFrame,
    Chord,
    SeparationModelResponse,
    SeparationModelsListResponse,
    TranscribeResponse,
)
from api.services.job_manager import JobManager
from api.utils import cpu_usage
from api.services.reprocess import ReprocessError, create_reprocess_job
from src.instrument_transcription.muscriptor_instruments import format_instruments, parse_instruments
from api.workers.task_queue import task_queue
from api.utils.exceptions import JobNotFoundException, TooManyJobsException
from api.utils.logging import get_logger
from api.config import settings

logger = get_logger("jobs_routes")

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])



@router.get("/separation-models", response_model=SeparationModelsListResponse)
async def list_separation_models():
    """Return available separation models for the UI model selector."""
    from src.source_separation import list_models, DEFAULT_MODEL_KEY

    models = [
        SeparationModelResponse(
            key=m.key,
            display_name=m.display_name,
            stems=list(m.stems),
            description=m.description,
        )
        for m in list_models()
    ]
    return SeparationModelsListResponse(models=models, default_model=DEFAULT_MODEL_KEY)


@router.get("", response_model=JobListResponse)
async def list_jobs(
    status: Optional[JobStatus] = Query(None, description="Filter by job status"),
    limit: int = Query(100, ge=1, le=1000, description="Maximum number of jobs to return"),
    offset: int = Query(0, ge=0, description="Number of jobs to skip"),
    db: Session = Depends(get_db)
):
    jobs = JobManager.get_all_jobs(db, status=status, limit=limit, offset=offset)
    total = db.query(Job).count() if not status else db.query(Job).filter_by(status=status).count()

    return JobListResponse(
        jobs=[JobResponse.model_validate(job) for job in jobs],
        total=total,
        limit=limit,
        offset=offset
    )


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    return JobResponse.model_validate(job)


@router.get("/{job_id}/status", response_model=JobStatusResponse)
async def get_job_status(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    response = JobStatusResponse.model_validate(job)
    response.server_time = time.time()
    if job.status in (JobStatus.QUEUED, JobStatus.PROCESSING):
        response.cpu_percent = cpu_usage.machine_percent()
    return response


@router.get("/{job_id}/results", response_model=JobResultsResponse)
async def get_job_results(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    job_storage_path = settings.get_job_storage_path(job_id)

    separated_dir = job_storage_path / "separated"
    transcription_dir = job_storage_path / "transcription"
    chords_dir = job_storage_path / "chords"

    stems = []
    if separated_dir.exists():
        for stem_file in separated_dir.glob("*.mp3"):
            stems.append(stem_file.stem.split("_")[-1])

    instruments_dir = job_storage_path / "instruments"

    frames_available = (transcription_dir / f"{job_id}_processed_frames.json").exists()
    instruments_available = (instruments_dir / f"{job_id}_instruments.json").exists()
    chords_available = (chords_dir / f"{job_id}_chords.json").exists()

    return JobResultsResponse(
        job_id=job.id,
        status=job.status,
        progress=job.progress,
        input_filename=job.input_filename,
        audio_type=job.audio_type,
        duration=job.duration,
        tempo_bpm=job.tempo_bpm,
        stems=stems if stems else None,
        frames_available=frames_available,
        instruments_available=instruments_available,
        chords_available=chords_available,
        num_frames=job.num_frames,
        num_chords=job.num_chords,
        processing_time=job.processing_time if job.is_complete else None
    )


@router.get("/{job_id}/stems", response_model=StemsListResponse)
async def list_stems(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    job_storage_path = settings.get_job_storage_path(job_id)
    separated_dir = job_storage_path / "separated"

    if not separated_dir.exists():
        return StemsListResponse(job_id=job_id, stems=[])

    stems = []
    for stem_file in separated_dir.glob("*.mp3"):
        stem_name = stem_file.stem.split("_")[-1]
        stems.append(StemInfo(
            name=stem_name,
            filename=stem_file.name,
            size_bytes=stem_file.stat().st_size,
            download_url=f"/api/v1/jobs/{job_id}/stems/{stem_name}"
        ))

    return StemsListResponse(job_id=job_id, stems=stems)


@router.get("/{job_id}/stems/{stem_name}")
async def download_stem(
    job_id: str,
    stem_name: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    job_storage_path = settings.get_job_storage_path(job_id)
    separated_dir = job_storage_path / "separated"

    stem_files = list(separated_dir.glob(f"*_{stem_name}.mp3"))

    if not stem_files:
        raise JobNotFoundException(f"Stem '{stem_name}' not found for job {job_id}")

    stem_file = stem_files[0]

    return FileResponse(
        path=stem_file,
        media_type="audio/mpeg",
        filename=stem_file.name
    )



@router.get("/{job_id}/frames", response_model=FramesResponse)
async def get_processed_frames(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    job_storage_path = settings.get_job_storage_path(job_id)
    frames_file = job_storage_path / "transcription" / f"{job_id}_processed_frames.json"

    if not frames_file.exists():
        raise JobNotFoundException(f"Processed frames not found for job {job_id}")

    with open(frames_file, 'r') as f:
        data = json.load(f)

    frames = [ProcessedFrame(**frame) for frame in data.get("processed_frames", [])]

    return FramesResponse(
        job_id=job_id,
        metadata=data.get("metadata", {}),
        processed_frames=frames,
        frame_count=data.get("frame_count", len(frames))
    )


@router.get("/{job_id}/instruments", response_model=InstrumentsResponse)
async def get_instruments(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    job_storage_path = settings.get_job_storage_path(job_id)
    instruments_file = job_storage_path / "instruments" / f"{job_id}_instruments.json"

    if not instruments_file.exists():
        raise JobNotFoundException(f"Instrument transcription not found for job {job_id}")

    with open(instruments_file, "r") as f:
        data = json.load(f)

    tracks = {}
    for instrument, track_data in data.get("tracks", {}).items():
        notes = [InstrumentNote(**note) for note in track_data.get("notes", [])]
        tracks[instrument] = InstrumentTrackResponse(
            instrument=instrument,
            num_notes=track_data.get("num_notes", len(notes)),
            duration=track_data.get("duration", 0.0),
            notes=notes,
        )

    metadata = data.get("metadata", {})
    return InstrumentsResponse(
        job_id=job_id,
        tracks=tracks,
        duration=metadata.get("duration", 0.0),
        total_notes=metadata.get("total_notes", 0),
        tempo_bpm=metadata.get("tempo_bpm"),
    )


@router.get("/{job_id}/chords", response_model=ChordsResponse)
async def get_chords(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    job_storage_path = settings.get_job_storage_path(job_id)
    chords_file = job_storage_path / "chords" / f"{job_id}_chords.json"

    if not chords_file.exists():
        raise JobNotFoundException(f"Chords not found for job {job_id}")

    with open(chords_file, 'r') as f:
        data = json.load(f)

    chords = [Chord(**chord) for chord in data.get("chords", [])]

    return ChordsResponse(
        job_id=job_id,
        chords=chords,
        duration=data.get("duration", 0.0),
        sample_rate=data.get("sample_rate"),
        tempo_bpm=data.get("tempo_bpm"),
        key_info=data.get("key_info"),
        num_chords=len(chords)
    )


@router.post("/{job_id}/cancel", response_model=CancelJobResponse)
async def cancel_job(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)

    if job.status not in [JobStatus.QUEUED, JobStatus.PROCESSING]:
        raise HTTPException(
            status_code=400,
            detail=f"Job {job_id} cannot be cancelled (current status: {job.status.value})"
        )

    job_storage_path = settings.get_job_storage_path(job_id)
    cancelled = task_queue.cancel_job(job_id, job_storage_path)

    if not cancelled:
        # Job finished naturally in the window between our status check and
        # the kill — refresh the DB record and report what actually happened.
        db.refresh(job)
        logger.info(
            f"Job {job_id} could not be cancelled — it finished with status {job.status.value}"
        )
        return CancelJobResponse(
            job_id=job_id,
            message=f"Job already finished with status: {job.status.value}",
            cancelled=False,
        )

    JobManager.update_job_status(db, job_id, JobStatus.CANCELLED)
    logger.info(f"Job {job_id} cancelled and storage cleaned up")

    return CancelJobResponse(
        job_id=job_id,
        message="Job cancelled and storage cleaned up",
        cancelled=True,
    )


@router.post("/{job_id}/retry", response_model=TranscribeResponse)
async def retry_job(
    job_id: str,
    db: Session = Depends(get_db)
):
    """Re-run a failed (or cancelled) job.

    Reuses the audio already on disk when available (a download/upload that
    succeeded before a later stage failed), so the user doesn't have to
    re-upload the file or re-download the URL. Falls back to re-downloading
    from the original URL if the input file is gone.
    """
    job = JobManager.get_job(db, job_id)

    if job.status not in [JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.QUEUED]:
        raise HTTPException(
            status_code=400,
            detail=f"Job {job_id} cannot be retried (current status: {job.status.value})",
        )

    if not task_queue.can_accept_job():
        raise TooManyJobsException(settings.max_concurrent_jobs)

    # Prefer the already-downloaded/uploaded audio so we skip Stage 0 entirely.
    input_path = Path(job.input_file_path) if job.input_file_path else None
    has_input = input_path is not None and input_path.exists()

    if not has_input and not job.source_url:
        # Upload job whose input file is gone — nothing to reprocess from.
        raise HTTPException(
            status_code=409,
            detail="Original audio is no longer available. Please re-upload the file.",
        )

    from api.routes.transcription import run_pipeline_task
    from api.middleware.context import get_trace_id

    job = JobManager.reset_job_for_retry(db, job_id)

    if has_input:
        # source_url=None tells the pipeline to skip the download stage and
        # process the existing file directly.
        await task_queue.submit_job(
            job_id,
            run_pipeline_task,
            job_id,
            input_path,
            trace_id=get_trace_id(),
            source_url=None,
            separation_model=job.separation_model,
            audio_type=job.audio_type,
            instruments=job.instruments,
        )
        message = "Retrying from existing audio — no re-download needed."
    else:
        # Input file is gone but we still have the source URL: re-download it.
        await task_queue.submit_job(
            job_id,
            run_pipeline_task,
            job_id,
            None,
            trace_id=get_trace_id(),
            source_url=job.source_url,
            separation_model=job.separation_model,
            audio_type=job.audio_type,
            instruments=job.instruments,
        )
        message = "Retrying — re-downloading audio from source URL."

    logger.info(f"Job {job_id} resubmitted for retry (reuse_input={has_input})")

    return TranscribeResponse(job_id=job_id, status=job.status, message=message)


@router.patch("/{job_id}/rename", response_model=JobResponse)
async def rename_job(
    job_id: str,
    body: RenameJobRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)
    name = body.display_name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="display_name must not be empty")
    job.display_name = name
    db.commit()
    db.refresh(job)
    # Keep the cloud copy's name in step (no-op if unpublished / no cloud).
    from api.services.storage_publisher import try_sync_job_metadata
    background_tasks.add_task(try_sync_job_metadata, job_id)
    return job


@router.delete("/{job_id}", response_model=DeleteJobResponse)
async def delete_job(
    job_id: str,
    db: Session = Depends(get_db)
):
    job = JobManager.get_job(db, job_id)

    job_storage_path = settings.get_job_storage_path(job_id)
    if job_storage_path.exists():
        shutil.rmtree(job_storage_path)
        logger.info(f"Deleted storage for job {job_id}")

    JobManager.delete_job(db, job_id)

    return DeleteJobResponse(
        job_id=job_id,
        message="Job and associated files deleted successfully",
        deleted=True
    )


@router.post("/{job_id}/reprocess", response_model=TranscribeResponse, status_code=status.HTTP_202_ACCEPTED)
async def reprocess_job(
    job_id: str,
    body: ReprocessRequest,
    db: Session = Depends(get_db),
):
    """Process a song's audio again with different settings, as a NEW song.

    The original song is left untouched so the two can be compared.
    """
    if not task_queue.can_accept_job():
        raise TooManyJobsException(settings.max_concurrent_jobs)
    try:
        AudioType(body.audio_type)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"Unknown audio_type {body.audio_type!r}")

    instruments = format_instruments(parse_instruments(body.instruments))
    try:
        job, input_path = create_reprocess_job(db, job_id, body.audio_type, instruments)
    except ReprocessError as e:
        raise HTTPException(status_code=409, detail=str(e))

    from api.routes.transcription import run_pipeline_task
    from api.middleware.context import get_trace_id

    await task_queue.submit_job(
        job.id,
        run_pipeline_task,
        job.id,
        input_path,
        trace_id=get_trace_id(),
        source_url=None,
        separation_model=job.separation_model,
        audio_type=job.audio_type,
        instruments=job.instruments,
    )
    return TranscribeResponse(
        job_id=job.id, status=job.status, message=f"Processing again as {job.display_name}."
    )
