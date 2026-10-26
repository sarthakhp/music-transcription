"""Pull-based job queue in Firebase Storage, so a phone can submit songs.

Bucket layout (all written by the phone except the status updates):
    uploads/<request_id>/<filename>   the audio file
    queue/<request_id>.json           request + status, see QueueEntry below

Any worker (this Mac app, later a cloud GPU) claims a request by rewriting its
JSON with `if_generation_match`, so two workers can never both win. A claim is a
lease: a worker that dies stops extending `lease_until` and the request becomes
claimable again. Finished jobs reach the viewer through the normal publish step
(index.json); the queue entry only carries progress and the resulting job id.
"""

import asyncio
import json
import threading
import time
import uuid
from pathlib import Path

from google.api_core.exceptions import PreconditionFailed

from api.config import settings
from api.database.models import AudioType, JobStatus
from api.database.session import SessionLocal
from api.services.audio_trim import trim_audio
from api.services.job_manager import JobManager
from api.services.job_notifications import notify_job_result
from api.services.reprocess import create_reprocess_job
from src.instrument_transcription.muscriptor_instruments import format_instruments, parse_instruments
from api.services.storage_publisher import _get_bucket, is_configured
from api.services.mac_notifications import notify_mac
from api.utils.failure_messages import explain_failure
from api.utils.logging import get_logger
from api.workers.task_queue import task_queue

logger = get_logger("cloud_queue")

LEASE_SECONDS = 120
WORKER_ID = f"{settings.cloud_queue_worker_name}-{uuid.uuid4().hex[:8]}"

_started = False


def _now() -> float:
    return time.time()


def _read(blob) -> dict | None:
    try:
        return json.loads(blob.download_as_bytes())
    except Exception:
        return None


def _write(blob, entry: dict, generation: int | None = None) -> None:
    kwargs = {"if_generation_match": generation} if generation is not None else {}
    blob.upload_from_string(
        json.dumps(entry), content_type="application/json", **kwargs
    )


def _claimable(entry: dict) -> bool:
    status = entry.get("status")
    if status == "queued":
        return True
    return status in ("claimed", "processing") and entry.get("lease_until", 0) < _now()


def _wanted(entry: dict) -> bool:
    """Whether this worker is configured to take [entry] at all."""
    only = entry.get("only_worker")
    if only:  # the request names its worker (used for testing a specific one)
        return only == settings.cloud_queue_worker_name
    if entry.get("source_url") and not settings.cloud_queue_accept_urls:
        return False
    if entry.get("instruments") and not settings.cloud_queue_accept_instruments:
        return False
    waited = _now() - entry.get("created_at", 0)
    return entry.get("status") != "queued" or waited >= settings.cloud_queue_min_age_seconds


def _try_claim(bucket, blob) -> dict | None:
    """Atomically claim [blob]'s request. Returns the entry, or None if lost."""
    fresh = bucket.get_blob(blob.name)
    if fresh is None:
        return None
    entry = _read(fresh)
    if not entry or not _claimable(entry) or not _wanted(entry):
        return None
    entry.update(status="claimed", claimed_by=WORKER_ID, lease_until=_now() + LEASE_SECONDS)
    try:
        _write(fresh, entry, generation=fresh.generation)
    except PreconditionFailed:
        return None
    return entry


def _start_url_job(entry: dict) -> str:
    """Create a job for a pasted link; the pipeline downloads it as stage 0."""
    from api.routes.transcription import run_pipeline_task
    from api.services.youtube_downloader import fetch_metadata

    url = entry["source_url"]
    audio_type = AudioType(entry.get("audio_type", "mixed"))
    instruments = format_instruments(parse_instruments(entry.get("instruments")))
    metadata = fetch_metadata(url, check_duration=False)
    safe_title = "".join(
        c if c.isalnum() or c in " -_." else "_" for c in metadata.title
    )[:128].strip() or "audio"

    db = SessionLocal()
    try:
        job = JobManager.create_job(
            db=db, input_filename=f"{safe_title}.mp3", file_size=0,
            source_type="url", source_url=url, video_title=metadata.title,
            audio_type=audio_type.value, instruments=instruments,
        )
        asyncio.run(
            task_queue.submit_job(
                job.id, run_pipeline_task, job.id, None,
                source_url=url, audio_type=audio_type.value, instruments=instruments,
            )
        )
        return job.id
    finally:
        db.close()


def _start_reprocess_job(entry: dict) -> str:
    """Process an existing song again: a new song from the old one's audio."""
    from api.routes.transcription import run_pipeline_task

    audio_type = AudioType(entry.get("audio_type", "mixed"))
    instruments = format_instruments(parse_instruments(entry.get("instruments")))
    db = SessionLocal()
    try:
        job, input_path = create_reprocess_job(db, entry["reprocess_of"], audio_type.value, instruments)
        asyncio.run(
            task_queue.submit_job(
                job.id, run_pipeline_task, job.id, input_path,
                audio_type=audio_type.value, instruments=instruments,
            )
        )
        return job.id
    finally:
        db.close()


def _start_job(bucket, entry: dict) -> str:
    """Download the upload, create the local job and hand it to the task queue."""
    if entry.get("reprocess_of"):
        return _start_reprocess_job(entry)
    if entry.get("source_url"):
        return _start_url_job(entry)

    from src.audio_io import normalize_audio_format

    filename = Path(entry["filename"]).name
    audio_type = AudioType(entry.get("audio_type", "mixed"))
    instruments = format_instruments(parse_instruments(entry.get("instruments")))
    upload = bucket.blob(f"uploads/{entry['id']}/{filename}")

    db = SessionLocal()
    try:
        job = JobManager.create_job(
            db=db, input_filename=filename, file_size=0, audio_type=audio_type.value,
            instruments=instruments,
        )
        input_path = settings.get_job_storage_path(job.id) / "input" / filename
        input_path.parent.mkdir(parents=True, exist_ok=True)
        upload.download_to_filename(str(input_path))
        input_path = trim_audio(input_path, entry.get("trim_start"), entry.get("trim_end"))
        job.file_size = input_path.stat().st_size
        db.commit()
        input_path = normalize_audio_format(input_path)
        JobManager.update_file_paths(db, job.id, input_file_path=str(input_path))

        from api.routes.transcription import run_pipeline_task
        asyncio.run(
            task_queue.submit_job(
                job.id, run_pipeline_task, job.id, input_path,
                audio_type=audio_type.value, instruments=instruments,
            )
        )
        return job.id
    finally:
        db.close()


def _title(entry: dict) -> str:
    return entry.get("title") or entry.get("filename") or "Your song"


def _report(bucket, running: dict[str, str]) -> None:
    """Push progress for each job this worker runs; drop finished ones."""
    for request_id, job_id in list(running.items()):
        db = SessionLocal()
        try:
            job = JobManager.get_job(db, job_id)
            status = job.status
            progress = job.progress
            stage = job.stage.value if job.stage else None
            error = job.error_message
            title = job.display_name or job.video_title or job.input_filename
        finally:
            db.close()

        blob = bucket.get_blob(f"{settings.cloud_queue_prefix}{request_id}.json")
        entry = _read(blob) if blob else None
        if entry is None or entry.get("claimed_by") != WORKER_ID:
            running.pop(request_id)  # lost the lease or entry removed
            continue

        entry.update(
            job_id=job_id, title=title, progress=progress, stage=stage,
            lease_until=_now() + LEASE_SECONDS,
        )
        if status == JobStatus.COMPLETED:
            entry.update(status="done", progress=100)
            running.pop(request_id)
            notify_job_result(entry.get("notify_topic"), request_id, _title(entry), True)
            notify_mac("Song ready", _title(entry))
        elif status == JobStatus.FAILED:
            entry.update(status="failed", error=error)
            running.pop(request_id)
            notify_job_result(entry.get("notify_topic"), request_id, _title(entry), False, error)
            notify_mac("Song failed", f"{_title(entry)}: {error or 'processing failed'}")
        else:
            entry["status"] = "processing"
        _write(blob, entry, generation=blob.generation)


def poll_once(running: dict[str, str]) -> None:
    bucket = _get_bucket()
    _report(bucket, running)
    if not task_queue.can_accept_job():
        return
    for blob in bucket.list_blobs(prefix=settings.cloud_queue_prefix):
        if not blob.name.endswith(".json") or not task_queue.can_accept_job():
            continue
        entry = _try_claim(bucket, blob)
        if entry is None:
            continue
        logger.info(f"Claimed phone request {entry['id']} ({entry.get('filename')})")
        try:
            running[entry["id"]] = _start_job(bucket, entry)
            notify_mac("Picked up a song from your phone", _title(entry))
        except Exception as e:
            logger.error(f"Could not start request {entry['id']}: {e}", exc_info=True)
            entry.update(status="failed", error=explain_failure(str(e)), error_details=str(e)[:400])
            _write(bucket.blob(blob.name), entry)


def _loop() -> None:
    running: dict[str, str] = {}
    while True:
        try:
            poll_once(running)
        except Exception as e:
            logger.error(f"Cloud queue poll failed: {e}", exc_info=True)
        time.sleep(settings.cloud_queue_poll_seconds)


def start_worker() -> None:
    """Start the background poller once, if cloud publishing is configured."""
    global _started
    if _started or not (is_configured() and settings.cloud_queue_enabled):
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="cloud_queue").start()
    logger.info(f"Cloud queue worker started ({WORKER_ID}, every {settings.cloud_queue_poll_seconds}s)")
