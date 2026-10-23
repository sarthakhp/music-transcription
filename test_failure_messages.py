from api.utils.failure_messages import explain_failure


def test_known_causes_get_actionable_sentences():
    assert "upload" in explain_failure("ERROR: Sign in to confirm you're not a bot").lower()
    assert "404" in explain_failure("HTTP Error 404: Not Found")
    assert "shorter clip" in explain_failure("CUDA out of memory")


def test_matching_ignores_case():
    assert explain_failure("VIDEO UNAVAILABLE") == explain_failure("video unavailable")


def test_unknown_or_empty_errors_get_a_plain_fallback():
    for raw in ("KeyError: 'x'", "", None):
        message = explain_failure(raw)
        assert message.startswith("Processing failed")
        assert "KeyError" not in message
