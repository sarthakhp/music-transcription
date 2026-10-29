# Music Transcription — Backend

## Code Navigation
- **Always use Serena MCP tools** for code reading, symbol lookup, and navigation. Never use default Read/Grep/Glob or Explore agents for code analysis.
- Activate the project via Serena at session start.

## Architecture
- **FastAPI** backend at `api/` — routes, services, workers, database
- **SQLite** database via SQLAlchemy at `api.db`; schema migrations in `api/database/session.py` using additive `ALTER TABLE ADD COLUMN` (no Alembic)
- **Job pipeline**: upload → separate stems → transcribe vocal pitch → instrument notes → chord detection → store results. Per-job `audio_type` (`mixed` default | `vocals` | `instrumental`, `AudioType` in `api/database/models.py`) decides which stages run; it flows route → `JobManager.create_job` → `task_queue` kwargs → `job_runner --audio-type` → `PipelineWorker`, and retry reuses `job.audio_type`. `vocals`/`instrumental` skip separation (original is the only stem) and the model download. Skipped stages still write **empty-but-valid** frames/instruments/chords JSON, because the viewer errors on a missing frames or chords file.
- **Storage**: audio files in `files/`, processed outputs in `storage/`, models in `models/`
- **Packaging**: `packaging/` builds the macOS `.app` via pywebview; the Flutter web frontend is bundled inside

## Key Files
| File | Purpose |
|------|---------|
| `api/main.py` | FastAPI app, CORS middleware (`allow_origin_regex` for localhost dev) |
| `api/config.py` | Settings via pydantic (`cors_allow_localhost`, origins, etc.) |
| `api/routes/jobs.py` | Job CRUD, rename (`PATCH /{id}/rename`), results endpoints |
| `api/database/session.py` | DB init + `_migrate_db()` for additive schema migrations |
| `api/database/models.py` | SQLAlchemy Job model (`display_name` column added) |
| `api/models/schemas.py` | Pydantic response schemas (`JobResponse`, `RenameJobRequest`, etc.) |
| `api/workers/` | Background processing workers (`pipeline_worker.py` = stage logic, `task_queue.py` = subprocess spawn, `job_runner.py` = CLI entry) |
| `api/services/storage_publisher.py` | Publishes completed jobs to Firebase Storage; `sync_job_metadata` pushes display name / audio type to an already-published job |
| `api/services/cloud_library.py` + `api/routes/cloud.py` | List the cloud index and **import** a cloud-only job into local storage (same id, same on-disk layout, so every existing endpoint serves it) |
| `api/services/settings_sync.py` | Per-song viewer settings at `settings/<job_id>.json` in the bucket (`GET/PUT /api/v1/cloud/jobs/{id}/settings`) |
| `packaging/launcher.py` | pywebview launcher — `private_mode=False` required for preferences |

## Dev Workflow
- Start backend: `python run_api.py` (port 47821)
- Frontend dev server talks to backend at `http://localhost:47821`
- CORS: `cors_allow_localhost=true` in config allows all `http://localhost:*` origins
- To deploy frontend to the installed DMG: run `../music-transcription-viewer/scripts/deploy_launchpad.sh`

## Schema Migrations
Never use Alembic — use additive `ALTER TABLE ADD COLUMN` in `_migrate_db()`:
```python
if "column_name" not in columns:
    conn.execute(text("ALTER TABLE jobs ADD COLUMN column_name TYPE"))
    conn.commit()
```

## Cloud storage (Firebase)
Layout: `index.json` (summaries), `jobs/<id>/{manifest,frames,chords,instruments}.json` + `*.mp3`, `settings/<id>.json`. Reads are public via download-token URLs; **anonymous writes are denied** (only the backend's service account writes), so the hosted viewer/phone are read-only.
- **Never overwrite a bucket object without keeping its `firebaseStorageDownloadTokens` metadata.** The hosted viewer's `FIREBASE_INDEX_URL` (a CI variable, also baked into the deployed `main.dart.js`) includes `index.json`'s token; losing it breaks the hosted site. Use `bucket.get_blob()` (loads metadata; `blob()` + `exists()` does not) or `blob.patch()`.
- Settings objects use a deterministic token (`uuid5(NAMESPACE_URL, "music-transcription-settings:<id>")`) so clients build the URL from the job id alone; the Dart side mirrors it (`settingsToken`).
- Manifest/index carry `display_name` and `audio_type`; `PATCH /rename` syncs them in a background task.
- **Publishing can be cut short**: it runs at the end of the job subprocess, and `task_queue.shutdown` kills jobs 30s after the app quits (this left a finished job local-only once). Uploads are parallel to stay fast, and `publish_missing_jobs()` (startup hook after 20s, plus `POST /api/v1/cloud/sync`) publishes any COMPLETED job absent from the index, skipping ones completed in the last 5 min unless forced. Check `logs/job_<id>.log` for a missing "Published job" line.

## Testing the backend safely
- Run a scratch server with `MT_DATA_DIR=<tmp> CHORD_MODEL_PATH=<repo model> uvicorn api.main:app --port <other>`; `MT_WEB_DIR=<flutter build/web>` serves the frontend from it.
- **The repo `.env` enables Firebase publishing.** A scratch server that completes a job publishes to the REAL bucket. Blank `FIREBASE_CREDENTIALS_PATH`/`FIREBASE_STORAGE_BUCKET` unless the test is deliberately read-only cloud access, and delete any test objects afterwards.

## CORS Setup
```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_origin_regex=r"http://localhost:\d+" if settings.cors_allow_localhost else None,
    ...
)
```

## Gotchas
- `pywebview private_mode=False` — required or SharedPreferences (Flutter) won't persist
- Backend files inside the installed `.app` are at `Contents/Resources/backend/api/`. `deploy_launchpad.sh` (viewer repo) rsyncs `api/` there; `src/`, `requirements`, bundled Python/ffmpeg changes still need `packaging/macos/build.sh`. The app must be restarted, and the user's DB is migrated on next start
- Job `display_name` overrides `video_title` and `input_filename` for display

## DMG Debugging

**Live logs** — tail this while the app is running:
```bash
tail -f ~/Library/Application\ Support/MusicTranscriber/logs/launcher.log
```
All `dlog(...)` calls in `launcher.py` write here with timestamps.

**Hot-patching `launcher.py`** — no rebuild needed, just copy and restart the app:
```bash
cp packaging/launcher.py /Applications/MusicTranscriber.app/Contents/Resources/launcher.py
```

**What requires a full rebuild** (`bash packaging/macos/build.sh`):
- `setup_deps.py` or `requirements-launcher.txt` changes (venv packages)
- Flutter web build changes (or use `deploy_launchpad.sh` for just the frontend)
- Bundled Python/ffmpeg changes

## pywebview `create_file_dialog` file_types format

pywebview validates filter strings with a strict regex — the format must be `"Description(*.ext1;*.ext2)"` with **no space before `(`** and **no slashes in the description**:

```python
# Correct
file_types = ("Audio Video(*.mp3;*.wav;*.flac)", "JSON(*.json)", "All(*.*)")

# Wrong — slash in description, space before paren
file_types = ("Audio/Video Files (*.mp3;*.wav)", "All Files (*.*)")
```

The HTTP picker bridge (`_PickerHandler` on port 47823) is what the Flutter app uses to trigger the native dialog — it bypasses WKWebView's gesture-context restriction on pywebview's JS API.

## Tempo detection
`src/vocal_transcription/tempo_estimator.py` (numpy+librosa only) is the primary detector: multi-envelope tempogram, harmonic-support scoring with a prior around 110 BPM, refined from the beat grid. BeatNet is kept as a fallback but fails here (madmom needs the removed `np.int`), so don't rely on it. Half/double and 3:2 ambiguity remains, which is why the viewer lets users edit BPM.

## Cloud job queue (phone uploads)
`api/services/cloud_queue.py`: a background thread (started 25s after boot, `CLOUD_QUEUE_ENABLED`, polls every `CLOUD_QUEUE_POLL_SECONDS`=30) lists `queue/*.json` in the Firebase bucket and claims requests with `if_generation_match`, so only one worker wins. A claim is a 120s lease extended while the job runs. The phone uploads `uploads/<id>/<file>` then writes `queue/<id>.json` (`status: queued`, `audio_type`, `filename`); the worker reports `claimed → processing → done|failed` plus `job_id` and progress back into that JSON. Results reach the viewer through the normal publish step. Each list call is a billed Storage operation, which is why the poll is 30s, not faster. Test it with a scratch server that keeps real FIREBASE_* env and `PUBLISH_ON_COMPLETE=false`, then delete the `uploads/test-*` and `queue/test-*` objects.

## Cloud worker (Modal)
`cloud/modal_worker.py`: `check_queue` (CPU, every 2 min) starts `run_worker` (GPU, L4) when a phone-submitted song has waited 90s unclaimed or a lease expired. `run_worker` runs the same `cloud_queue.poll_once` loop as the Mac, configured by `CLOUD_QUEUE_WORKER_NAME` / `CLOUD_QUEUE_MIN_AGE_SECONDS` / `CLOUD_QUEUE_ACCEPT_URLS=false` (links stay Mac-only). Needs the Modal secret `firebase-service-account` (`SERVICE_ACCOUNT_JSON`, `STORAGE_BUCKET`). Deploy: `.venv/bin/python -m modal deploy cloud/modal_worker.py`; Modal CLI is in this venv and logged in as sarthakpatel2002.

## Voice-only pitch (flute and other single instruments)
CREPE alone can lose a steady instrument tone for seconds (its Viterbi decode returns zero confidence), leaving holes in flute recordings. Voice-only jobs (`audio_type=vocals`) set `use_backup_trackers`: `swiftf0_tracker.py` (SwiftF0, tiny and ~40x faster than CREPE; optional, skipped if `swift-f0` is not installed) and `pyin_tracker.py` (pYIN) each produce a pitch track on CREPE's 10 ms grid, and `pitch_filler.py` fills only frames CREPE dropped, taking the first backup (SwiftF0, then pYIN) that heard a pitch. A fill is moved by whole octaves to sit near the pitch range of CREPE's confident frames (the note is what matters, not its octave), and stretches shorter than 5 frames (50 ms) are dropped as noise. Confident CREPE frames are never changed; filled frames keep the backup's own confidence so the viewer's confidence slider can hide them. Evaluated on one flute recording (no ground truth, so agreement not accuracy): voiced 60.7% -> 80.5%, longest hole 6.3s -> 0.73s; SwiftF0 names the same note as confident CREPE frames 98% of the time (pYIN 94%), counting any octave as the same. Songs with vocals (`mixed`) are unchanged. `test_pitch_filler.py` covers the fill rules. `swift-f0` must also be installed in the DMG's venv (`pip install swift-f0`) and is in the Modal image.

## Instrument notes (MuScriptor) and the instrument list
Songs and music-only jobs get their instrument notes from MuScriptor (Kyutai + Mirelo, weights CC BY-NC 4.0, so personal use) when it is set up, otherwise from Basic Pitch (which cannot be steered). `MuscriptorTranscriber` (`src/instrument_transcription/muscriptor_transcriber.py`) runs it as a **subprocess in its own venv** because it needs newer numpy/torch than the rest of the pipeline. It is enabled only when both exist (`settings.muscriptor_enabled`): the python at `<data dir>/muscriptor/venv/bin/python` and the weights at `<data dir>/models/muscriptor/medium/model.safetensors` (+ `config.json`), or `MUSCRIPTOR_PYTHON` / `MUSCRIPTOR_MODEL_PATH`. Setup: `uv venv <data>/muscriptor/venv --python 3.12 && VIRTUAL_ENV=... uv pip install muscriptor`, then copy the weights (the official repos are gated behind a Hugging Face login; a checksum-verified copy was used). The user's optional instrument list (`muscriptor_instruments.py`, 33 groups; voice and drums are excluded) travels: client -> `instruments` in the queue entry / upload form -> `jobs.instruments` column (comma-separated, kept for retries) -> `--instruments` -> `PipelineWorker.instruments` -> `--instruments` of the MuScriptor CLI. Empty means every musical instrument. Output is folded into the viewer's two layers (bass family -> `bass`, everything else -> `other`; drums/voice dropped) and every note carries its `instrument` name for a future per-instrument display. Voice-only jobs never use it. The Modal worker has no MuScriptor, so it declines requests that name instruments (`CLOUD_QUEUE_ACCEPT_INSTRUMENTS=false`) and the Mac handles them. A scratch-server test with MuScriptor: set `MUSCRIPTOR_PYTHON`/`MUSCRIPTOR_MODEL_PATH`, `FIREBASE_*` blank and `CLOUD_QUEUE_ENABLED=false`.

## Published JSON is gzip-compressed
`storage_publisher.upload_json_bytes` stores frames/chords/instruments with `Content-Encoding: gzip` (frames.json ~5.6 MB becomes ~0.8 MB for browsers/apps; the storage server decompresses for clients that do not accept gzip). `scripts/compress_published_json.py` converted the existing objects in place, keeping their download tokens so every URL and cached copy stays valid.

## Job watchdog and Mac notifications
`api/workers/stall_watchdog.py` + `TaskQueue._kill_stalled_jobs` (checked every ~30 s) kill a running job whose (status, stage, progress, stage_progress) has not changed for `JOB_STALL_SECONDS` (900) and mark it FAILED with a plain message; a job process that exits non-zero is also marked FAILED (before, it stayed "processing" forever). An interrupted job is never resumed mid-pipeline: on restart orphans are marked failed and the queue entry's lease expires, so a worker re-runs it from the start. `api/services/mac_notifications.py` shows macOS banners (osascript, Darwin only) when `cloud_queue` picks up, finishes or fails a phone request.
