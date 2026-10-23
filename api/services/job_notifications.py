"""Push notifications to the phone when a queued song finishes or fails.

The phone subscribes to a private, random FCM topic and puts its name in the
queue entry (`notify_topic`); whichever worker finishes the song sends to it.
Best effort: a notification problem never affects the job.
"""

from api.utils.logging import get_logger

logger = get_logger("job_notifications")


def notify_job_result(topic: str | None, request_id: str, title: str, succeeded: bool, error: str | None = None) -> None:
    if not topic:
        return
    try:
        from firebase_admin import messaging

        body = title if succeeded else f"{title}: {(error or 'processing failed')[:120]}"
        messaging.send(
            messaging.Message(
                topic=topic,
                notification=messaging.Notification(
                    title="Song ready" if succeeded else "Song failed",
                    body=body,
                ),
                data={"request_id": request_id, "status": "done" if succeeded else "failed"},
                android=messaging.AndroidConfig(priority="high"),
            )
        )
        logger.info(f"Notified phone about {request_id}")
    except Exception as e:  # noqa: BLE001 - never fail a job over a notification
        logger.warning(f"Could not notify phone about {request_id}: {e}")
