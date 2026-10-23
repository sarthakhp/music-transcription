"""Plain-language reasons for failed jobs.

A failed job's `error_message` is what the app shows people, so it should say
what went wrong and what to do about it. The raw exception text is still logged
and kept as `error_details` for debugging.
"""
from typing import Optional

# (substring to look for in the lowercased error, what to tell the person)
_RULES = (
    ("sign in to confirm", "YouTube asked for a sign-in, so the link couldn't be downloaded. Try uploading the audio file instead."),
    ("video unavailable", "That video isn't available (removed, private or blocked in this region). Try another link or upload the audio."),
    ("private video", "That video is private. Try another link or upload the audio."),
    ("unsupported url", "That link isn't one we can download from. Paste a direct video or audio link, or upload the file."),
    ("http error 403", "The site refused the download. Try uploading the audio file instead."),
    ("http error 404", "That link doesn't lead anywhere (404). Check it and try again."),
    ("unable to download", "The download from that link failed. Check the link, or upload the audio instead."),
    ("no such file", "The audio file for this song is missing from the computer that processed it. Upload it again."),
    ("invalid data found when processing input", "That file couldn't be read as audio. Try a different file or format (mp3, wav, m4a)."),
    ("moov atom not found", "That file is incomplete or damaged. Try uploading it again."),
    ("could not decode", "That file couldn't be read as audio. Try a different file or format (mp3, wav, m4a)."),
    ("out of memory", "This ran out of memory. Try a shorter clip."),
    ("no space left", "The computer that processed this ran out of disk space. Free some space and process it again."),
    ("timed out", "Processing took too long and was stopped. Try a shorter clip."),
    ("no audio", "No audio was found in that file."),
    ("source audio", "The original audio for this song is no longer available, so it can't be processed again. Upload it again."),
)

_FALLBACK = "Processing failed. Try again, and if it keeps failing, try a different file."


def explain_failure(raw: Optional[str]) -> str:
    """Turn a raw exception message into a sentence a person can act on."""
    text = (raw or "").strip()
    lowered = text.lower()
    for needle, message in _RULES:
        if needle in lowered:
            return message
    return _FALLBACK
