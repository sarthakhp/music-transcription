"""GPU worker on Modal for songs submitted from the phone.

Runs the same queue protocol as the Mac app (api/services/cloud_queue.py), so
the phone never knows which worker handled a song. It only takes songs that
have waited a while (the Mac gets first pick) and never takes pasted links
(YouTube blocks datacenter addresses).

    check_queue  CPU, every 2 minutes: looks at the queue; if a song is waiting,
                 starts run_worker.
    run_worker   GPU: claims and processes songs until the queue is empty.

Deploy with:  .venv/bin/python -m modal deploy cloud/modal_worker.py
Needs a Modal secret named "firebase-service-account" holding SERVICE_ACCOUNT_JSON
(the contents of firebase-service-account.json) and STORAGE_BUCKET.
"""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = "/app"
GPU = "L4"
MIN_AGE_SECONDS = 90  # let the Mac claim first

# Spending guards (an L4 costs ~$0.80/hour, so 40 minutes/day is at most ~$16 a
# month even if something loops). Raise these deliberately, never by accident.
MAX_RUN_SECONDS = 20 * 60
DAILY_GPU_SECONDS = 40 * 60
SECRET = modal.Secret.from_name("firebase-service-account")

app = modal.App("music-transcriber-worker")

# --- Images -----------------------------------------------------------------

watcher_image = modal.Image.debian_slim(python_version="3.12").pip_install("firebase-admin")

worker_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg", "libsndfile1", "libmagic1")
    .pip_install_from_requirements(str(ROOT / "requirements-api.txt"))
    .pip_install(
        "numpy<2.4", "scipy", "librosa", "soundfile", "torch", "torchaudio",
        "audio-separator[gpu]>=0.41.0", "torchcodec", "torchcrepe", "swift-f0", "onnxruntime-gpu",
        "pretty_midi", "mido", "tqdm", "ffmpeg-python", "pydub",
        "mir-eval", "resampy", "audioread", "matplotlib", "scikit-learn", "typing-extensions",
    )
    # Basic Pitch would pull in TensorFlow; its ONNX backend needs none of it.
    .pip_install("basic-pitch==0.4.0", extra_options="--no-deps")
    .add_local_dir(ROOT / "api", f"{APP_DIR}/api", copy=True, ignore=["__pycache__"])
    .add_local_dir(ROOT / "src", f"{APP_DIR}/src", copy=True, ignore=["__pycache__"])
    .add_local_dir(ROOT / "models", f"{APP_DIR}/models", copy=True)
    # Bake the separation model into the image so a cold start doesn't download it.
    .run_commands(
        f"cd {APP_DIR} && python -c \""
        "from src.source_separation import SeparationConfig, download_model_if_needed; "
        "download_model_if_needed(SeparationConfig())\""
    )
)

# --- Shared setup -----------------------------------------------------------


def _configure_environment(test: bool = False, publish: bool = False) -> None:
    """Point the backend at Firebase and this container, before it is imported."""
    credentials = Path("/tmp/firebase-service-account.json")
    credentials.write_text(os.environ["SERVICE_ACCOUNT_JSON"])
    os.environ.update(
        FIREBASE_CREDENTIALS_PATH=str(credentials),
        FIREBASE_STORAGE_BUCKET=os.environ["STORAGE_BUCKET"],
        MT_DATA_DIR="/tmp/mt",
        CHORD_MODEL_PATH=f"{APP_DIR}/models/chord_detection/btc_model.pt",
        CLOUD_QUEUE_WORKER_NAME="cloud",
        CLOUD_QUEUE_MIN_AGE_SECONDS=str(MIN_AGE_SECONDS),
        CLOUD_QUEUE_ACCEPT_URLS="false",
        # No MuScriptor in this image yet, so leave requests that name instruments to the Mac.
        CLOUD_QUEUE_ACCEPT_INSTRUMENTS="false",
        PUBLISH_ON_COMPLETE="true",
    )
    if test:
        # An isolated queue, no waiting for the Mac, and (by default) nothing published.
        os.environ.update(
            CLOUD_QUEUE_PREFIX="queue-test/",
            CLOUD_QUEUE_MIN_AGE_SECONDS="0",
            PUBLISH_ON_COMPLETE="true" if publish else "false",
        )


def _budget_blob(bucket):
    """Today's GPU-seconds counter, one small file per UTC day."""
    return bucket.blob(f"budget/cloud-{datetime.now(timezone.utc):%Y%m%d}.json")


def _gpu_seconds_used(bucket) -> float:
    blob = _budget_blob(bucket)
    return json.loads(blob.download_as_bytes())["gpu_seconds"] if blob.exists() else 0.0


def _add_gpu_seconds(bucket, seconds: float) -> None:
    # Only one run_worker exists at a time (max_containers=1), so this
    # read-modify-write cannot race.
    _budget_blob(bucket).upload_from_string(
        json.dumps({"gpu_seconds": _gpu_seconds_used(bucket) + seconds}),
        content_type="application/json",
    )


# --- Functions --------------------------------------------------------------


@app.function(image=worker_image, gpu=GPU, secrets=[SECRET], timeout=MAX_RUN_SECONDS, max_containers=1)
def run_worker(test: bool = False, publish: bool = False) -> None:
    """Process queued songs until nothing is left for ~30 seconds."""
    import sys
    _configure_environment(test, publish)
    sys.path.insert(0, APP_DIR)
    os.chdir(APP_DIR)

    from api.database.session import init_db
    from api.services import cloud_queue
    from api.services.storage_publisher import _get_bucket

    init_db()
    bucket = _get_bucket()
    started = time.time()
    running: dict[str, str] = {}
    idle_polls = 0
    try:
        while idle_polls < 3:
            if _gpu_seconds_used(bucket) + (time.time() - started) >= DAILY_GPU_SECONDS:
                break  # today's GPU budget is spent; leave the rest for the Mac
            cloud_queue.poll_once(running)
            idle_polls = 0 if running else idle_polls + 1
            time.sleep(10)
    finally:
        _add_gpu_seconds(bucket, time.time() - started)


@app.function(image=watcher_image, secrets=[SECRET], schedule=modal.Period(minutes=2), timeout=120)
def check_queue() -> None:
    """Start the GPU worker only when a song is actually waiting for it."""
    import firebase_admin
    from firebase_admin import credentials, storage

    if not firebase_admin._apps:
        firebase_admin.initialize_app(
            credentials.Certificate(json.loads(os.environ["SERVICE_ACCOUNT_JSON"])),
            {"storageBucket": os.environ["STORAGE_BUCKET"]},
        )
    now = time.time()
    if _gpu_seconds_used(storage.bucket()) >= DAILY_GPU_SECONDS:
        return  # today's GPU budget is spent
    for blob in storage.bucket().list_blobs(prefix="queue/"):
        entry = json.loads(blob.download_as_bytes())
        if entry.get("source_url") or entry.get("instruments") or entry.get("only_worker") not in (None, "cloud"):
            continue  # links and instrument requests are Mac-only; some requests are pinned to another worker
        pinned = entry.get("only_worker") == "cloud"  # no need to give the Mac a head start
        waiting = entry.get("status") == "queued" and (
            pinned or now - entry.get("created_at", now) >= MIN_AGE_SECONDS
        )
        abandoned = entry.get("status") in ("claimed", "processing") and entry.get("lease_until", 0) < now
        if waiting or abandoned:
            run_worker.spawn()
            return


@app.local_entrypoint()
def test(publish: bool = False) -> None:
    """Run the worker once against the isolated test queue.

    Nothing is published unless --publish is given (then it really publishes).
    """
    run_worker.remote(test=True, publish=publish)


@app.local_entrypoint()
def kick() -> None:
    """Start the real worker right now instead of waiting for the next check."""
    run_worker.spawn()
