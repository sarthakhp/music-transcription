"""One-off: redo the instrument notes of songs that came out with none.

Between enabling MuScriptor and fixing its command line, every song processed
with no instruments ticked got zero instrument notes. This reruns MuScriptor on
each such song's saved instrumental audio, rewrites its instruments file, and
replaces the published copy in place (keeping its download token).

Usage (against the installed app's data):
  MT_DATA_DIR="$HOME/Library/Application Support/MusicTranscriber" \
    .venv/bin/python scripts/repair_empty_instruments.py [--dry-run]
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.config import settings  # noqa: E402
from api.database.models import AudioType, Job, JobStatus  # noqa: E402
from api.database.session import SessionLocal  # noqa: E402
from api.services.storage_publisher import _get_bucket, _viewer_instruments, is_configured, upload_json_bytes  # noqa: E402
from src.instrument_transcription.exporter import export_instrument_transcription  # noqa: E402
from src.instrument_transcription.muscriptor_transcriber import MuscriptorTranscriber  # noqa: E402


def instrument_audio(job: Job) -> Path | None:
    root = settings.get_job_storage_path(job.id)
    stems = sorted((root / "separated").glob("*_instrumental.mp3"))
    if stems:
        return stems[0]
    inputs = [p for p in (root / "input").glob("*") if p.is_file()]
    return inputs[0] if job.audio_type == AudioType.INSTRUMENTAL and inputs else None


def local_notes(path: Path) -> int:
    return json.loads(path.read_text())["metadata"].get("total_notes", 0) if path.exists() else -1


def published_is_empty(blob) -> bool:
    data = json.loads(blob.download_as_bytes())  # decompressed by the library
    return data.get("total_notes", 0) == 0


def republish(bucket, job: Job, path: Path) -> None:
    blob = bucket.get_blob(f"jobs/{job.id}/instruments.json")
    if blob is None or not published_is_empty(blob):
        return
    metadata = dict(blob.metadata or {})
    upload_json_bytes(blob, json.dumps(_viewer_instruments(json.loads(path.read_text()), job.id)).encode())
    blob.metadata = metadata
    blob.patch()
    print("  republished", flush=True)


def main(dry_run: bool) -> None:
    if not settings.muscriptor_enabled:
        sys.exit("MuScriptor is not set up for this data dir.")
    transcriber = MuscriptorTranscriber(settings.muscriptor_python, settings.muscriptor_model_path)
    bucket = _get_bucket() if is_configured() else None
    db = SessionLocal()
    try:
        jobs = db.query(Job).filter(Job.status == JobStatus.COMPLETED, Job.audio_type != AudioType.VOCALS).all()
        for job in jobs:
            path = settings.get_job_storage_path(job.id) / "instruments" / f"{job.id}_instruments.json"
            name = job.display_name or job.video_title or job.input_filename
            notes = local_notes(path)
            if notes < 0:
                continue
            if notes == 0:
                audio = instrument_audio(job)
                if audio is None:
                    print(f"skip {name}: no instrument audio on this computer", flush=True)
                    continue
                print(f"{'would redo' if dry_run else 'redoing'} {name}", flush=True)
                if dry_run:
                    continue
                tempo = json.loads(path.read_text())["metadata"].get("tempo_bpm")
                wanted = [i for i in (job.instruments or "").split(",") if i]
                result = transcriber.transcribe(audio, wanted)
                export_instrument_transcription(result, path, tempo_bpm=tempo)
                print(f"  {result.total_notes} notes", flush=True)
                notes = result.total_notes
            if notes > 0 and bucket is not None and not dry_run:
                republish(bucket, job, path)
    finally:
        db.close()


if __name__ == "__main__":
    main("--dry-run" in sys.argv)
