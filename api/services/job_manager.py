import shutil
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, List
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_

from api.database.models import Job, JobStatus, ProcessingStage


def utc_now():
    return datetime.now(timezone.utc)
from api.utils.exceptions import JobNotFoundException, TooManyJobsException
from api.utils.logging import get_logger
from api.config import settings
from api.utils import stage_timing

logger = get_logger("job_manager")


class JobManager:
    
    @staticmethod
    def create_job(
        db: Session,
        input_filename: str,
        file_size: int,
        source_type: str = "file",
        source_url: Optional[str] = None,
        video_title: Optional[str] = None,
        separation_model: Optional[str] = None,
        audio_type: str = "mixed",
        instruments: Optional[str] = None,
    ) -> Job:
        active_jobs = JobManager.count_active_jobs(db)
        if active_jobs >= settings.max_concurrent_jobs:
            raise TooManyJobsException(settings.max_concurrent_jobs)

        job_id = str(uuid.uuid4())
        job = Job(
            id=job_id,
            input_filename=input_filename,
            file_size=file_size,
            source_type=source_type,
            source_url=source_url,
            video_title=video_title,
            separation_model=separation_model,
            audio_type=audio_type,
            instruments=instruments,
            status=JobStatus.QUEUED,
            progress=0,
            created_at=utc_now()
        )

        db.add(job)
        db.commit()
        db.refresh(job)

        logger.info(f"Created job {job_id} for file {input_filename} (model={separation_model}, audio_type={audio_type})")
        return job
    
    @staticmethod
    def get_job(db: Session, job_id: str) -> Job:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise JobNotFoundException(job_id)
        return job
    
    @staticmethod
    def get_all_jobs(
        db: Session,
        status: Optional[JobStatus] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[Job]:
        query = db.query(Job)
        
        if status:
            query = query.filter(Job.status == status)
        
        query = query.order_by(Job.created_at.desc())
        query = query.limit(limit).offset(offset)
        
        return query.all()
    
    @staticmethod
    def update_job_status(
        db: Session,
        job_id: str,
        status: JobStatus,
        error_message: Optional[str] = None
    ) -> Job:
        job = JobManager.get_job(db, job_id)
        job.status = status

        if status == JobStatus.PROCESSING and not job.started_at:
            job.started_at = utc_now()

        if status in [JobStatus.COMPLETED, JobStatus.FAILED]:
            job.completed_at = utc_now()
            job.stage_timings = stage_timing.close(job.stage_timings)
            job.progress = 100 if status == JobStatus.COMPLETED else job.progress
        
        if error_message:
            job.error_message = error_message
        
        db.commit()
        db.refresh(job)
        
        logger.info(f"Job {job_id} status updated to {status}")
        return job
    
    @staticmethod
    def remove_superseded_failures(db: Session, done: Job) -> int:
        """Delete failed/cancelled jobs for the same source URL as a job that
        just completed (e.g. a run killed by a restart, then resubmitted)."""
        if not done.source_url:
            return 0
        stale = db.query(Job).filter(
            Job.id != done.id,
            Job.source_url == done.source_url,
            Job.status.in_([JobStatus.FAILED, JobStatus.CANCELLED]),
        ).all()
        for old in stale:
            path = settings.get_job_storage_path(old.id)
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)
            db.delete(old)
            logger.info(f"Removed job {old.id}: superseded by completed job {done.id}")
        db.commit()
        return len(stale)

    @staticmethod
    def reset_job_for_retry(db: Session, job_id: str) -> Job:
        """Reset a terminal (failed/cancelled) job back to QUEUED so it can be
        reprocessed. Clears stage/progress/error/timing but keeps source info
        and any already-downloaded input on disk."""
        job = JobManager.get_job(db, job_id)
        job.status = JobStatus.QUEUED
        job.stage = None
        job.progress = 0
        job.error_message = None
        job.message = None
        job.started_at = None
        job.completed_at = None
        job.stage_timings = None

        db.commit()
        db.refresh(job)

        logger.info(f"Job {job_id} reset for retry")
        return job

    @staticmethod
    def update_job_stage(
        db: Session,
        job_id: str,
        stage: ProcessingStage,
        progress: int,
        message: Optional[str] = None,
        stage_progress: int = 0,
    ) -> Job:
        job = JobManager.get_job(db, job_id)
        if job.stage != stage:
            job.stage_timings = stage_timing.enter(job.stage_timings, stage.value)
        job.stage = stage
        job.progress = progress
        job.stage_progress = stage_progress

        if message is not None:
            job.message = message

        db.commit()
        db.refresh(job)

        logger.debug(f"Job {job_id} stage: {stage}, progress: {progress}%, stage_progress: {stage_progress}%")
        return job
    
    @staticmethod
    def update_job_metadata(
        db: Session,
        job_id: str,
        duration: Optional[float] = None,
        tempo_bpm: Optional[float] = None,
        num_frames: Optional[int] = None,
        num_chords: Optional[int] = None
    ) -> Job:
        job = JobManager.get_job(db, job_id)

        if duration is not None:
            job.duration = duration
        if tempo_bpm is not None:
            job.tempo_bpm = tempo_bpm
        if num_frames is not None:
            job.num_frames = num_frames
        if num_chords is not None:
            job.num_chords = num_chords

        db.commit()
        db.refresh(job)

        logger.debug(f"Job {job_id} metadata updated")
        return job

    @staticmethod
    def update_file_paths(
        db: Session,
        job_id: str,
        input_file_path: Optional[str] = None,
        original_mp3_path: Optional[str] = None,
        stem_paths: Optional[dict] = None,
        frames_json_path: Optional[str] = None,
        instruments_json_path: Optional[str] = None,
        chords_json_path: Optional[str] = None
    ) -> Job:
        job = JobManager.get_job(db, job_id)

        if input_file_path is not None:
            job.input_file_path = str(input_file_path)
        if original_mp3_path is not None:
            job.original_mp3_path = str(original_mp3_path)
        if stem_paths is not None:
            job.stem_paths = {k: str(v) for k, v in stem_paths.items()}
        if frames_json_path is not None:
            job.frames_json_path = str(frames_json_path)
        if instruments_json_path is not None:
            job.instruments_json_path = str(instruments_json_path)
        if chords_json_path is not None:
            job.chords_json_path = str(chords_json_path)

        db.commit()
        db.refresh(job)

        logger.debug(f"Job {job_id} file paths updated")
        return job

    @staticmethod
    def delete_job(db: Session, job_id: str) -> bool:
        job = JobManager.get_job(db, job_id)
        db.delete(job)
        db.commit()
        
        logger.info(f"Job {job_id} deleted")
        return True
    
    @staticmethod
    def count_active_jobs(db: Session) -> int:
        return db.query(Job).filter(
            or_(
                Job.status == JobStatus.QUEUED,
                Job.status == JobStatus.PROCESSING
            )
        ).count()
    
    @staticmethod
    def cleanup_old_jobs(db: Session, days: int = None) -> int:
        if days is None:
            days = settings.job_retention_days
        
        cutoff_date = utc_now() - timedelta(days=days)
        
        old_jobs = db.query(Job).filter(
            and_(
                Job.completed_at < cutoff_date,
                or_(
                    Job.status == JobStatus.COMPLETED,
                    Job.status == JobStatus.FAILED
                )
            )
        ).all()
        
        count = len(old_jobs)
        for job in old_jobs:
            db.delete(job)
        
        db.commit()
        logger.info(f"Cleaned up {count} old jobs")
        return count

