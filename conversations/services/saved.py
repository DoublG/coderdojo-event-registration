"""Saved messages and reminders in team chats."""

from datetime import datetime, timedelta

from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts.models import User

from .. import access
from ..models import Message, SavedMessage, Side
from .base import ConversationError


def toggle_save(message: Message, user: User) -> bool:
    """Save a team chat message for later, or take it off the saved list.
    Returns whether it's saved now."""
    if not message.conversation.is_team_chat or message.is_deleted:
        raise ConversationError(_("Only a message in a team chat can be saved."))
    deleted, _rows = SavedMessage.objects.filter(user=user, message=message).delete()
    if deleted:
        return False
    SavedMessage.objects.create(user=user, message=message)
    return True


def remind(message: Message, user: User, choice: str, now: datetime | None = None) -> SavedMessage:
    """Bring a team chat message back as a notification in an hour, tomorrow
    at 9:00 or in a week; it's saved too."""
    if not message.conversation.is_team_chat or message.is_deleted:
        raise ConversationError(_("Only a message in a team chat can come back as a reminder."))
    now = now or timezone.now()
    if choice == "hour":
        when = now + timedelta(hours=1)
    elif choice == "tomorrow":
        when = timezone.localtime(now).replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
    elif choice == "week":
        when = now + timedelta(days=7)
    else:
        raise ConversationError(_("Pick when to be reminded."))
    saved, _created = SavedMessage.objects.update_or_create(
        user=user, message=message, defaults={"remind_at": when, "reminded_at": None}
    )
    return saved


def send_reminders(now: datetime | None = None) -> int:
    """The reminders that are due (beat, every minute): a notification in the
    dojo's bell, as long as the person can still read the chat."""
    from notifications.services import notify

    now = now or timezone.now()
    sent = 0
    due = SavedMessage.objects.filter(remind_at__lte=now, reminded_at__isnull=True).select_related(
        "user", "message__conversation__dojo"
    )
    for saved in due:
        message = saved.message
        conversation = message.conversation
        if not message.is_deleted and access.side_in(saved.user, conversation) == Side.TEAM:
            notify(
                saved.user,
                gettext_lazy("Reminder: %(text)s"),
                url=reverse("chat_conversation", args=[conversation.pk]) + f"#message-{message.pk}",
                dojo=conversation.dojo,
                params={"text": " ".join(message.body.split())[:80]},
            )
            sent += 1
        saved.reminded_at = now
        saved.save(update_fields=["reminded_at"])
    return sent
