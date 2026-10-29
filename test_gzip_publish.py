import gzip
import json
from unittest import mock

from api.services import storage_publisher


def test_json_is_stored_gzipped_and_decompresses_to_the_original():
    blob = mock.Mock()
    raw = json.dumps({"frames": list(range(1000))}).encode()
    storage_publisher.upload_json_bytes(blob, raw)
    assert blob.content_encoding == "gzip"
    sent = blob.upload_from_string.call_args.args[0]
    assert len(sent) < len(raw)
    assert gzip.decompress(sent) == raw
    assert blob.upload_from_string.call_args.kwargs["content_type"] == "application/json"
