import shutil
from pathlib import Path
from fastapi import APIRouter, UploadFile, File, Form, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.database.session import get_db
from api.models.schemas import TranscribeResponse
from api.services.job_manager import JobManager
from api.workers.task_queue import task_queue
from api.workers.pipeline_worker import PipelineWorker
from api.config import settings
from api.database.models import AudioType
from api.utils.exceptions import (
    FileTooLargeException,
    InvalidAudioFileException,
    TooManyJobsException
)
from api.utils.logging import get_logger
from src.audio_io import normalize_audio_format
from src.instrument_transcription.muscriptor_instruments import format_instruments, parse_instruments

logger = get_logger("transcription_routes")

router = APIRouter(prefix="/api/v1", tags=["transcription"])

ALLOWED_EXTENSIONS = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".webm"}
ALLOWED_MIME_TYPES = {
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
    "audio/flac",
    "audio/mp4",
    "audio/x-m4a",
    "audio/ogg",
    "audio/webm"
}


def validate_audio_file(file: UploadFile) -> None:
    if not file.filename:
        raise InvalidAudioFileException("No filename provided")
    
    file_ext = Path(file.filename).suffix.lower()
    if file_ext not in ALLOWED_EXTENSIONS:
        raise InvalidAudioFileException(
            f"Invalid file type. Allowed types: {', '.join(ALLOWED_EXTENSIONS)}"
        )
    
    if file.content_type and file.content_type not in ALLOWED_MIME_TYPES:
        logger.warning(f"Unexpected MIME type: {file.content_type} for file {file.filename}")


async def save_upload_file(upload_file: UploadFile, destination: Path) -> int:
    destination.parent.mkdir(parents=True, exist_ok=True)
    
    file_size = 0
    with open(destination, "wb") as buffer:
        while chunk := await upload_file.read(8192):
            file_size += len(chunk)
            
            if file_size > settings.max_file_size_bytes:
                buffer.close()
                destination.unlink(missing_ok=True)
                raise FileTooLargeException(settings.max_file_size_mb)
            
            buffer.write(chunk)
    
    return file_size


def run_pipeline_task(
    job_id: str,
    input_audio_path: Path | None,
    trace_id: str | None = None,
    source_url: str | None = None,
    start_time: float | None = None,
    end_time: float | None = None,
    separation_model: str | None = None,
    audio_type: str = AudioType.MIXED.value,
    instruments: str | None = None,
):
    """Entry point for the pipeline subprocess (spawned by TaskQueue).

    Runs in a completely separate OS process. Must set up its own:
    - Logging (subprocess has no handlers by default)
    - Trace ID (ContextVars don't cross process boundaries)
    - DB session
    - Separation model download (spawn doesn't inherit parent memory)

    For URL jobs: input_audio_path is None and source_url is set.
    The pipeline worker downloads the audio as Stage 0.
    """
    import sys as _sys
    import traceback as _tb

    def _excepthook(exc_type, exc_value, exc_tb):
        msg = "".join(_tb.format_exception(exc_type, exc_value, exc_tb))
        print(f"[subprocess crash] {msg}", flush=True)
        # Also write directly to stderr in case stdout was redirected
        _sys.__stderr__.write(f"[subprocess crash] {msg}")
        _sys.__stderr__.flush()

    _sys.excepthook = _excepthook

    from api.utils.logging import setup_logging
    setup_logging()

    if trace_id:
        from api.middleware.context import set_trace_id
        set_trace_id(trace_id)

    from api.database.session import SessionLocal
    from api.database.models import JobStatus, ProcessingStage
    from api.services.progress_tracker import ProgressTracker

    # Mark the job as processing immediately — otherwise the UI shows a
    # frozen 0% with no stage while the ~600MB separation model downloads,
    # since that happens before the pipeline worker (and its tracker) exist.
    status_db = SessionLocal()
    try:
        JobManager.update_job_status(status_db, job_id, JobStatus.PROCESSING)
    finally:
        status_db.close()

    # Model-setup progress is folded into whichever stage runs first for this
    # job: DOWNLOAD for URL jobs (the real audio download follows it), or
    # SEPARATION for uploads (there's no download stage at all). Each stage
    # reserves its own leading 0-20% sub-range for this so it hands off to
    # that stage's normal progress reporting without the bar rewinding.
    model_setup_stage = ProcessingStage.DOWNLOAD if source_url else ProcessingStage.SEPARATION

    def model_download_progress(pct: int, message: str):
        db = SessionLocal()
        try:
            ProgressTracker(db, job_id).update_stage(model_setup_stage, int(pct * 0.2), message)
        finally:
            db.close()

    from src.source_separation import SeparationConfig, download_model_if_needed, DEFAULT_MODEL_KEY
    model_key = separation_model or DEFAULT_MODEL_KEY
    config = SeparationConfig(model_key=model_key)
    # Voice-only and music-only audio skip separation, so the (large) model
    # download would be wasted.
    if AudioType(audio_type) is AudioType.MIXED:
        download_model_if_needed(config, progress_callback=model_download_progress)

    from src.source_separation.memory import clear_memory

    db = SessionLocal()
    try:
        worker = PipelineWorker(
            db, job_id, separation_config=config, audio_type=AudioType(audio_type),
            instruments=parse_instruments(instruments),
        )
        worker.run(
            input_audio_path=input_audio_path,
            source_url=source_url,
            start_time=start_time,
            end_time=end_time,
        )
    finally:
        db.close()
        clear_memory("mps")
        clear_memory("cpu")


@router.post("/transcribe", response_model=TranscribeResponse, status_code=status.HTTP_202_ACCEPTED)
async def transcribe_audio(
    file: UploadFile = File(..., description="Audio file to transcribe"),
    separation_model: str | None = Form(None, description="Separation model key"),
    audio_type: AudioType = Form(AudioType.MIXED, description="What the audio contains: mixed, vocals or instrumental"),
    instruments: str | None = Form(None, description="Comma-separated instrument groups to look for; empty lets the model decide"),
    db: Session = Depends(get_db),
):
    logger.info(f"Received transcription request for file: {file.filename}")
    
    validate_audio_file(file)
    
    if not task_queue.can_accept_job():
        raise TooManyJobsException(settings.max_concurrent_jobs)
    
    from src.source_separation import DEFAULT_MODEL_KEY, get_model
    model_key = separation_model or DEFAULT_MODEL_KEY
    try:
        get_model(model_key)
    except KeyError as e:
        raise HTTPException(status_code=422, detail=str(e))

    job = JobManager.create_job(
        db=db,
        input_filename=file.filename,
        file_size=0,
        separation_model=model_key,
        audio_type=audio_type.value,
        instruments=format_instruments(parse_instruments(instruments)),
    )
    
    job_storage_path = settings.get_job_storage_path(job.id)
    input_dir = job_storage_path / "input"
    input_file_path = input_dir / file.filename
    
    try:
        file_size = await save_upload_file(file, input_file_path)

        JobManager.update_job_metadata(db, job.id, duration=None)
        job.file_size = file_size
        db.commit()

        logger.info(f"File saved: {input_file_path} ({file_size} bytes)")

        input_file_path = normalize_audio_format(input_file_path)
        JobManager.update_file_paths(db, job.id, input_file_path=str(input_file_path))

        from api.middleware.context import get_trace_id
        await task_queue.submit_job(
            job.id,
            run_pipeline_task,
            job.id,
            input_file_path,
            trace_id=get_trace_id(),
            separation_model=model_key,
            audio_type=audio_type.value,
            instruments=format_instruments(parse_instruments(instruments)),
        )
        
        logger.info(f"Job {job.id} submitted to task queue")
        
        return TranscribeResponse(
            job_id=job.id,
            status=job.status,
            message=f"Job created successfully. Processing started."
        )
        
    except Exception as e:
        logger.error(f"Failed to process upload for job {job.id}: {str(e)}")
        JobManager.delete_job(db, job.id)
        
        if input_file_path.exists():
            input_file_path.unlink()
        
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process upload: {str(e)}"
        )


@router.get("/queue/status")
async def get_queue_status():
    return task_queue.get_queue_status()

