"""The chat's mail jobs (conversations.announce): the beat schedule in
settings.CELERY_BEAT_SCHEDULE runs them."""

from celery import shared_task

from . import announce


@shared_task
def announce_due_messages() -> int:
    """Every minute: mail about the messages that waited long enough."""
    return announce.announce_due()


@shared_task
def send_message_summaries() -> int:
    """18:00: the daily summary for those who chose it."""
    return announce.send_daily_summaries()
