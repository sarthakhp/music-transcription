from datetime import datetime, timezone
from enum import Enum as PyEnum
from sqlalchemy import Column, String, Integer, Float, DateTime, Enum, Text, JSON
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()


def utc_now():
    return datetime.now(timezone.utc)


class JobStatus(str, PyEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProcessingStage(str, PyEnum):
    DOWNLOAD = "download"
    SEPARATION = "separation"
    TRANSCRIPTION = "transcription"
    INSTRUMENTS = "instruments"
    CHORDS = "chords"


class AudioType(str, PyEnum):
    """What the uploaded audio contains; decides which pipeline stages run."""
    MIXED = "mixed"              # vocals + music: separate, then transcribe everything
    VOCALS = "vocals"            # voice only: skip separation, instruments and chords
    INSTRUMENTAL = "instrumental"  # music only: skip separation and vocal pitch


class Job(Base):
    __tablename__ = "jobs"
    
    id = Column(String(36), primary_key=True, index=True)
    status = Column(Enum(JobStatus), default=JobStatus.QUEUED, nullable=False, index=True)
    stage = Column(Enum(ProcessingStage), nullable=True)
    progress = Column(Integer, default=0, nullable=False)
    stage_progress = Column(Integer, default=0, nullable=False)
    # {stage: {"start": epoch_s, "seconds": float|None}}; kept for future time estimates.
    stage_timings = Column(JSON, nullable=True)
    
    created_at = Column(DateTime, default=utc_now, nullable=False, index=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    error_message = Column(Text, nullable=True)
    message = Column(Text, nullable=True)
    
    source_type = Column(String(16), nullable=False, default="file")  # "file" | "url"
    source_url = Column(Text, nullable=True)
    video_title = Column(String(512), nullable=True)
    separation_model = Column(String(64), nullable=True)
    audio_type = Column(String(16), nullable=False, default=AudioType.MIXED.value)
    instruments = Column(Text, nullable=True)  # comma-separated MuScriptor groups; None = decide automatically

    input_filename = Column(String(255), nullable=False)
    display_name = Column(String(255), nullable=True)  # user-editable label
    file_size = Column(Integer, nullable=False)

    duration = Column(Float, nullable=True)
    tempo_bpm = Column(Float, nullable=True)
    num_frames = Column(Integer, nullable=True)
    num_chords = Column(Integer, nullable=True)

    input_file_path = Column(Text, nullable=True)
    original_mp3_path = Column(Text, nullable=True)
    stem_paths = Column(JSON, nullable=True)
    frames_json_path = Column(Text, nullable=True)
    instruments_json_path = Column(Text, nullable=True)
    chords_json_path = Column(Text, nullable=True)
    
    def __repr__(self):
        return f"<Job(id={self.id}, status={self.status}, stage={self.stage}, progress={self.progress}%)>"
    
    @property
    def is_complete(self) -> bool:
        return self.status in [JobStatus.COMPLETED, JobStatus.FAILED]
    
    @property
    def is_processing(self) -> bool:
        return self.status == JobStatus.PROCESSING
    
    @property
    def processing_time(self) -> float:
        if self.started_at and self.completed_at:
            return (self.completed_at - self.started_at).total_seconds()
        return 0.0

