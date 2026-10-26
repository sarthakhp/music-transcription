import os
from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, model_validator


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )

    api_host: str = Field(default="0.0.0.0", description="API server host")
    api_port: int = Field(default=8000, description="API server port")
    api_workers: int = Field(default=4, description="Number of worker processes")

    storage_path: Path = Field(default=Path("./storage"), description="Base storage directory")
    max_file_size_mb: int = Field(default=100, description="Maximum upload file size in MB")
    job_retention_days: int = Field(default=7, description="Days to keep completed jobs")

    max_concurrent_jobs: int = Field(default=3, description="Maximum concurrent processing jobs")
    job_stall_seconds: int = Field(default=900, description="Cancel a job whose progress has not changed for this long")
    enable_gpu: bool = Field(default=True, description="Enable GPU/MPS acceleration")

    database_url: str = Field(
        default="sqlite:///./api.db",
        description="Database connection URL"
    )

    cors_origins: str = Field(
        default="http://localhost:3000,http://localhost:8080,https://sarthakhp.github.io,http://localhost:60151,http://localhost:58877,http://localhost:51569",
        description="Comma-separated list of allowed CORS origins"
    )
    # Allow all localhost ports for Flutter dev server (random port each run)
    cors_allow_localhost: bool = Field(
        default=True,
        description="If true, allow all http://localhost:* origins"
    )

    log_level: str = Field(default="INFO", description="Logging level")
    log_file: Path = Field(default=Path("./logs/api.log"), description="Log file path")

    separation_model_path: Path = Field(
        default=Path("models/separation"),
        description="Path to source separation models"
    )
    chord_model_path: Path = Field(
        default=Path("models/chord_detection/btc_model.pt"),
        description="Path to chord detection model"
    )

    @model_validator(mode="after")
    def apply_data_dir(self) -> "Settings":
        """When MT_DATA_DIR is set (bundled app), redirect all user-data paths to it.

        This runs after all sources (.env file, env vars, Field defaults) are
        resolved, so it unconditionally wins and cannot be accidentally overridden
        by a stale .env file inside the bundle.
        """
        raw = os.environ.get("MT_DATA_DIR")
        if not raw:
            return self
        base = Path(raw).expanduser().resolve()
        self.storage_path = base / "storage"
        self.database_url = f"sqlite:///{base / 'api.db'}"
        self.log_file = base / "logs" / "api.log"
        self.separation_model_path = base / "models" / "separation"
        # Respect an explicit CHORD_MODEL_PATH (set by the launcher to the
        # bundled copy so we don't re-download the 12 MB file on every user machine).
        if not os.environ.get("CHORD_MODEL_PATH"):
            self.chord_model_path = base / "models" / "chord_detection" / "btc_model.pt"
        # MuScriptor lives in its own environment inside the data dir; it is only
        # used when both pieces are actually there (see muscriptor_enabled).
        if self.muscriptor_python is None:
            self.muscriptor_python = base / "muscriptor" / "venv" / "bin" / "python"
        if self.muscriptor_model_path is None:
            self.muscriptor_model_path = base / "models" / "muscriptor" / "medium" / "model.safetensors"
        return self

    # --- MuScriptor (instrument notes), optional ---
    # Both must exist for it to be used; otherwise instrument notes come from
    # Basic Pitch. It runs in its own Python environment (see
    # src/instrument_transcription/muscriptor_transcriber.py).
    muscriptor_python: Path | None = Field(
        default=None, description="Python executable of the environment that has muscriptor installed"
    )
    muscriptor_model_path: Path | None = Field(
        default=None, description="MuScriptor weights file (model.safetensors, with config.json beside it)"
    )

    @property
    def muscriptor_enabled(self) -> bool:
        return bool(
            self.muscriptor_python and self.muscriptor_model_path
            and self.muscriptor_python.exists() and self.muscriptor_model_path.exists()
        )

    # --- Remote publishing (Firebase Storage) ---
    # When both are set, completed jobs are published to Firebase Storage so the
    # hosted viewer can read them from anywhere. Left unset for local-only use.
    firebase_credentials_path: Path | None = Field(
        default=None,
        description="Path to the Firebase service account JSON key file",
    )
    firebase_storage_bucket: str | None = Field(
        default=None,
        description="Firebase Storage bucket name, e.g. my-project.appspot.com",
    )
    publish_on_complete: bool = Field(
        default=True,
        description="Auto-publish a job to remote storage once it completes",
    )

    cloud_queue_enabled: bool = Field(
        default=True,
        description="Claim phone-submitted jobs from the Firebase Storage queue",
    )
    cloud_queue_prefix: str = Field(
        default="queue/",
        description="Bucket folder holding queue entries (a different one isolates test runs)",
    )
    cloud_queue_worker_name: str = Field(
        default="mac",
        description="Prefix of this worker's id in claimed queue entries (mac, cloud)",
    )
    cloud_queue_min_age_seconds: int = Field(
        default=0,
        description="Only claim requests queued at least this long, giving other workers first pick",
    )
    cloud_queue_accept_urls: bool = Field(
        default=True,
        description="Claim pasted-link requests (off for cloud workers: YouTube blocks datacenter IPs)",
    )
    cloud_queue_accept_instruments: bool = Field(
        default=True,
        description="Claim requests that name instruments (off for workers without MuScriptor, which cannot honour them)",
    )
    cloud_queue_poll_seconds: int = Field(
        default=30,
        description="How often to list the cloud queue (each list is a billed Storage operation)",
    )

    @property
    def publish_enabled(self) -> bool:
        return bool(self.firebase_credentials_path and self.firebase_storage_bucket)

    @property
    def cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",")]
    
    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024
    
    def get_job_storage_path(self, job_id: str) -> Path:
        return self.storage_path / "jobs" / job_id
    
    def ensure_directories(self):
        self.storage_path.mkdir(parents=True, exist_ok=True)
        (self.storage_path / "jobs").mkdir(parents=True, exist_ok=True)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_directories()

