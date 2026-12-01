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


@shared_task
def send_scheduled_messages() -> int:
    """Every minute: send the team's scheduled messages that are due, and the
    reminders on saved messages."""
    from . import services

    return services.publish_due() + services.send_reminders()


@shared_task
def process_replies() -> int:
    """Every 2 minutes: post the answers by email from the replies mailbox
    (conversations.replies); nothing while the feature is off."""
    from . import replies

    if not replies.is_on():
        return 0
    return replies.ReplyProcessor().process()


@shared_task
def push_new_message(message_id: int) -> int:
    """A new message, pushed to its recipients' devices (conversations.push);
    queued when it's sent, on the default queue."""
    from . import push

    return push.push_message(message_id)
