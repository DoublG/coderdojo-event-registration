"""Changing a message: editing, deleting, pinning and reacting."""

from datetime import datetime, timedelta

from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.models import User

from ..models import Message, Reaction, Side
from .base import DELETE_HOURS, EDIT_MINUTES, ConversationError
from .live import _on_commit_update
from .writing import _clean_body


def edit(message: Message, user: User, body: str, now: datetime | None = None) -> Message:
    """The author changes their own message within `EDIT_MINUTES`."""
    now = now or timezone.now()
    if message.author_id != user.pk or message.is_deleted:
        raise ConversationError(_("You can only change your own messages."))
    if now - message.created_at > timedelta(minutes=EDIT_MINUTES):
        raise ConversationError(
            _("A message can only be changed in the first %(minutes)s minutes.") % {"minutes": EDIT_MINUTES}
        )
    message.body = _clean_body(body)
    message.edited_at = now
    message.save(update_fields=["body", "edited_at"])
    _on_commit_update(message)
    return message


def delete(message: Message, user: User, side: str, now: datetime | None = None) -> Message:
    """Deleted for everyone: its text is gone at once. The author within
    `DELETE_HOURS`; the dojo's team any message in a chat with a family, at
    any time ("Removed by the dojo")."""
    now = now or timezone.now()
    if message.is_deleted:
        return message
    if side == Side.TEAM and message.author_id != user.pk and not message.conversation.is_team_chat:
        # In a chat with a family the team removes anything; in a team chat
        # everyone deletes only their own.
        message.deleted_by = Message.DOJO
    elif message.author_id == user.pk:
        if now - message.created_at > timedelta(hours=DELETE_HOURS):
            raise ConversationError(
                _("A message can only be deleted in the first %(hours)s hours.") % {"hours": DELETE_HOURS}
            )
        message.deleted_by = Message.AUTHOR
    else:
        raise ConversationError(_("You can only delete your own messages."))
    message.body = ""
    message.deleted_at = now
    message.pinned_at = None
    message.save(update_fields=["body", "deleted_at", "deleted_by", "pinned_at"])
    message.reactions.all().delete()
    message.attachments.all().delete()
    _on_commit_update(message)
    return message


MAX_PINS = 3


def pin(message: Message, user: User, now: datetime | None = None) -> bool:
    """Pin a team chat message for its members (at most `MAX_PINS` per chat),
    or unpin it when it's pinned. Returns whether it's pinned now."""
    conversation = message.conversation
    message.refresh_from_db(fields=["pinned_at", "pinned_by", "deleted_at"])
    if not conversation.is_team_chat or message.is_deleted:
        raise ConversationError(_("Only a message in a team chat can be pinned."))
    if message.pinned_at is not None:
        message.pinned_at = None
        message.pinned_by = None
    else:
        if conversation.messages.filter(pinned_at__isnull=False).count() >= MAX_PINS:
            raise ConversationError(
                _("A chat has at most %(count)s pinned messages: unpin one first.") % {"count": MAX_PINS}
            )
        message.pinned_at = now or timezone.now()
        message.pinned_by = user
    message.save(update_fields=["pinned_at", "pinned_by"])
    _on_commit_update(message)
    return message.pinned_at is not None


def react(message: Message, user: User, emoji: str) -> Reaction | None:
    """`user`'s reaction to `message`: set, changed, or taken back when it's
    the same emoji again."""
    if emoji not in Reaction.EMOJI:
        raise ConversationError(_("Pick one of the reactions."))
    if message.is_deleted:
        raise ConversationError(_("This message was deleted."))
    existing = Reaction.objects.filter(message=message, user=user).first()
    result: Reaction | None
    if existing is not None and existing.emoji == emoji:
        existing.delete()
        result = None
    elif existing is not None:
        existing.emoji = emoji
        existing.save(update_fields=["emoji"])
        result = existing
    else:
        result = Reaction.objects.create(message=message, user=user, emoji=emoji)
    _on_commit_update(message)
    return result
