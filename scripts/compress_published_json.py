"""One-off: gzip the already-published frames/chords/instruments JSON.

Rewrites each object in place and keeps its download token, so every URL in
manifests (and every copy cached on a device) stays valid. Safe to re-run:
objects already gzip-encoded are skipped.

Usage: .venv/bin/python scripts/compress_published_json.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.services.storage_publisher import _get_bucket, upload_json_bytes  # noqa: E402

NAMES = ("frames.json", "chords.json", "instruments.json")


def main() -> None:
    bucket = _get_bucket()
    saved = 0
    for blob in bucket.list_blobs(prefix="jobs/"):
        if not blob.name.endswith(NAMES) or blob.content_encoding == "gzip":
            continue
        fresh = bucket.get_blob(blob.name)  # loads metadata, including the token
        raw = fresh.download_as_bytes(raw_download=True)
        metadata = dict(fresh.metadata or {})
        before = len(raw)
        fresh.metadata = metadata
        upload_json_bytes(fresh, raw)
        fresh.metadata = metadata
        fresh.patch()
        saved += before - (fresh.size or 0)
        print(f"{blob.name}: {before} -> {fresh.size}")
    print(f"Saved about {saved / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
