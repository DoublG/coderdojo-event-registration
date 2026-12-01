"""Every change to a chat (DATA_MODEL_MESSAGES.md §32): opening a dojo chat,
writing, editing, deleting, reacting, reading, marking done, muting and
reporting. Views, the consumer and the mail jobs call these; nothing else
writes the models. A rule broken raises `ConversationError` with a message
for the person.

After a change that others should see right away, `_broadcast` tells every
reader's open chat app over the channel layer (best effort, like
`notifications.services.notify`), and their unread counts are cleared from
the cache; both on commit, so a rolled-back message never shows up.
"""

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts.models import Ninja, User
from dojos.models import Dojo
from events.models import Event

from . import access
from .models import ChatSettings, Conversation, Delivery, Message, Participant, Reaction, Side

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)

MAX_LENGTH = 5000
EDIT_MINUTES = 15
DELETE_HOURS = 24
# A family that hasn't heard from the team, or written, in this many days.
FIRST_CONTACT_DAYS = 30
UNREAD_CACHE_SECONDS = 300
MUTE_CHOICES = {"8h": timedelta(hours=8), "week": timedelta(days=7), "always": timedelta(days=365 * 100)}


class ConversationError(Exception):
    """A change that isn't allowed, with a message for the person."""


# --- opening a chat -----------------------------------------------------------


def dojo_chat(dojo: Dojo, family: User) -> Conversation:
    """The family's chat with the dojo, made the first time it's needed,
    with the family's participant row."""
    conversation, _created = Conversation.objects.get_or_create(dojo=dojo, family=family, kind=Conversation.DOJO_CHAT)
    Participant.objects.get_or_create(conversation=conversation, user=family, defaults={"side": Side.FAMILY})
    return conversation


def open_as_family(user: User, dojo: Dojo) -> Conversation:
    """`user` opens their chat with `dojo` (Message this dojo)."""
    if not access.can_open_with(user, dojo):
        raise ConversationError(_("You can't write to this dojo here."))
    return dojo_chat(dojo, user)


def open_as_team(user: User, dojo: Dojo, family: User) -> Conversation:
    """A team member opens `family`'s chat with their dojo (Message the
    family): only a family the dojo may reach."""
    if not access.is_team(user, dojo):
        raise ConversationError(_("You can't write to families for this dojo."))
    if not access.is_reachable_family(dojo, family):
        raise ConversationError(_("This family isn't one of your dojo's families."))
    return dojo_chat(dojo, family)


# --- writing ------------------------------------------------------------------


def _clean_body(body: str) -> str:
    body = (body or "").strip()
    if not body:
        raise ConversationError(_("Write a message first."))
    if len(body) > MAX_LENGTH:
        raise ConversationError(
            _("A message can be at most %(max)s characters; this one has %(count)s.")
            % {"max": MAX_LENGTH, "count": len(body)}
        )
    return body


def _check_about(conversation: Conversation, ninja: Ninja | None, event: Event | None) -> None:
    if ninja is not None and not (
        conversation.family_id and ninja.guardianships.filter(guardian_id=conversation.family_id).exists()
    ):
        raise ConversationError(_("That child isn't in this family."))
    if event is not None and event.dojo_id != conversation.dojo_id:
        raise ConversationError(_("That session isn't one of this dojo's."))


def _is_first_contact(conversation: Conversation, now: datetime) -> bool:
    since = now - timedelta(days=FIRST_CONTACT_DAYS)
    return not conversation.messages.filter(created_at__gte=since, deleted_at__isnull=True).exists()


def _first_contacts_today(dojo: Dojo, now: datetime) -> int:
    start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return Message.objects.filter(
        conversation__dojo=dojo, side=Side.TEAM, first_contact=True, created_at__gte=start
    ).count()


def write(
    conversation: Conversation,
    author: User,
    body: str,
    *,
    side: str,
    reply_to: Message | None = None,
    about_ninja: Ninja | None = None,
    about_event: Event | None = None,
    now: datetime | None = None,
) -> Message:
    """`author` writes `body` in `conversation` on `side` (the caller got the
    side from `access`, so it's theirs). Saves the message, marks the chat
    read for the author, records who must be told (`Delivery`) and tells the
    other side: the team's bell for a family's message, a mail job for
    everyone (see `conversations.announce`)."""
    now = now or timezone.now()
    body = _clean_body(body)
    if conversation.family_id is None:
        raise ConversationError(_("This chat is closed."))
    if reply_to is not None and reply_to.conversation_id != conversation.pk:
        raise ConversationError(_("You can only quote a message from this chat."))
    _check_about(conversation, about_ninja, about_event)
    with transaction.atomic():
        # One writer at a time per chat: the first-contact count and the
        # needs-answer flag stay right when two people send at once.
        conversation = (
            Conversation.objects.select_for_update().select_related("dojo", "family").get(pk=conversation.pk)
        )
        first_contact = False
        if side == Side.TEAM and _is_first_contact(conversation, now):
            if _first_contacts_today(conversation.dojo, now) >= settings.MESSAGES_TEAM_FIRST_PER_DAY:
                raise ConversationError(
                    _(
                        "Your dojo already wrote first to %(count)s families today, the most for one day. "
                        "Answering families is never limited; for news to many families, use the Mail page."
                    )
                    % {"count": settings.MESSAGES_TEAM_FIRST_PER_DAY}
                )
            first_contact = True
        message = Message.objects.create(
            conversation=conversation,
            author=author,
            side=side,
            author_name=author.team_name if side == Side.TEAM else author.get_full_name() or author.get_username(),
            body=body,
            reply_to=reply_to,
            about_ninja=about_ninja,
            about_event=about_event,
            first_contact=first_contact,
            created_at=now,
        )
        conversation.last_message_at = now
        conversation.needs_answer = side == Side.FAMILY
        conversation.save(update_fields=["last_message_at", "needs_answer"])
        Participant.objects.update_or_create(
            conversation=conversation, user=author, defaults={"side": side, "last_read_at": now}
        )
        recipients = [r for r in _recipients(conversation, side) if r.pk != author.pk]
        Delivery.objects.bulk_create(
            [Delivery(message=message, user=recipient, created_at=now) for recipient in recipients]
        )
        if side == Side.FAMILY:
            _ring_the_bell(conversation)
        readers = _readers(conversation)
        transaction.on_commit(lambda: _after_change(conversation.pk, message.pk, readers, new=True))
    return message


def _recipients(conversation: Conversation, side: str) -> list[User]:
    """Who must be told about a message written on `side`: the family for the
    team's, every team member for the family's."""
    if side == Side.TEAM:
        family = conversation.family
        return [family] if family is not None else []
    return list(access.team_members(conversation.dojo))


def _readers(conversation: Conversation) -> list[int]:
    """Everyone who reads `conversation`: its family and the dojo's team."""
    team = list(access.team_members(conversation.dojo).values_list("pk", flat=True))
    return [*([conversation.family_id] if conversation.family_id else []), *team]


def _ring_the_bell(conversation: Conversation) -> None:
    """The dojo's bell: a family wrote (once until it's read)."""
    from dojos.team import notify_managers

    family = conversation.family
    notify_managers(
        conversation.dojo,
        gettext_lazy("New message from %(family)s"),
        url=reverse("chat_conversation", args=[conversation.pk]),
        params={"family": (family.get_full_name() or family.get_username()) if family else ""},
        once_unread=True,
    )


# --- changing a message ---------------------------------------------------------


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
    if side == Side.TEAM and message.author_id != user.pk:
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
    message.save(update_fields=["body", "deleted_at", "deleted_by"])
    message.reactions.all().delete()
    _on_commit_update(message)
    return message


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


# --- reading, done, mute, report ----------------------------------------------------


def mark_read(conversation: Conversation, user: User, side: str, now: datetime | None = None) -> None:
    """`user` has seen everything in `conversation` up to now."""
    now = now or timezone.now()
    participant, created = Participant.objects.get_or_create(
        conversation=conversation, user=user, defaults={"side": side, "last_read_at": now}
    )
    if not created and (participant.last_read_at is None or participant.last_read_at < now):
        participant.last_read_at = now
        participant.save(update_fields=["last_read_at"])
    Delivery.objects.filter(
        message__conversation=conversation, user=user, outcome__in=[Delivery.PENDING, Delivery.SUMMARY]
    ).update(outcome=Delivery.READ, decided_at=now)
    clear_unread(user.pk)
    # The other side's ticks turn blue.
    others = [p.user_id for p in conversation.participants.exclude(user=user)]
    last = conversation.messages.order_by("-created_at", "-pk").first()
    if last is not None and others:
        transaction.on_commit(lambda: _broadcast(conversation.pk, last.pk, others, new=False))


def mark_done(conversation: Conversation) -> None:
    """The team answered what the family asked, or nothing needs an answer."""
    if conversation.needs_answer:
        conversation.needs_answer = False
        conversation.save(update_fields=["needs_answer"])


def mute(conversation: Conversation, user: User, side: str, choice: str, now: datetime | None = None) -> None:
    """No mail about this chat for 8 hours, a week, always, or again
    (`choice` "off")."""
    now = now or timezone.now()
    if choice != "off" and choice not in MUTE_CHOICES:
        raise ConversationError(_("Pick how long to mute this chat."))
    participant, _created = Participant.objects.get_or_create(
        conversation=conversation, user=user, defaults={"side": side}
    )
    participant.muted_until = None if choice == "off" else now + MUTE_CHOICES[choice]
    participant.save(update_fields=["muted_until"])


def report(conversation: Conversation, user: User, reason: str, now: datetime | None = None) -> None:
    """`user` reports the chat to the organisation, which then may read it
    (and only then). Its admins get a notification."""
    from accounts.models import OrganisationRole
    from notifications.services import notify

    reason = (reason or "").strip()
    if not reason:
        raise ConversationError(_("Say briefly what's wrong, so the organisation knows what to look at."))
    conversation.reported_at = now or timezone.now()
    conversation.report_reason = reason[:MAX_LENGTH]
    conversation.reported_by = user
    conversation.save(update_fields=["reported_at", "report_reason", "reported_by"])
    for admin in User.objects.filter(organisation_roles__role=OrganisationRole.ADMIN, is_active=True).distinct():
        notify(
            admin,
            gettext_lazy("A chat with %(dojo)s was reported"),
            url=reverse("manage_reported_chat", args=[conversation.pk]),
            params={"dojo": conversation.dojo.name},
            organisation=True,
        )


def set_mail_frequency(user: User, frequency: str) -> None:
    if frequency not in {ChatSettings.EACH, ChatSettings.DAILY}:
        raise ConversationError(_("Pick how often you'd like a mail."))
    ChatSettings.objects.update_or_create(user=user, defaults={"mail_frequency": frequency})


def mail_frequency(user: User) -> str:
    settings_row = ChatSettings.objects.filter(user=user).first()
    return settings_row.mail_frequency if settings_row else ChatSettings.EACH


# --- unread counts --------------------------------------------------------------


def _unread_key(user_id: int) -> str:
    return f"conversations:unread:{user_id}"


def clear_unread(*user_ids: int) -> None:
    cache.delete_many([_unread_key(user_id) for user_id in user_ids])


def unread_counts(user: User) -> dict[str, int]:
    """{"family": chats of the family with unread messages, "team": the
    team's chats with families that need an answer}, cached per account."""
    key = _unread_key(user.pk)
    cached: dict[str, int] | None = cache.get(key)
    if cached is not None:
        return cached
    from .queries import family_unread_count, team_waiting_count

    counts = {"family": family_unread_count(user), "team": team_waiting_count(user)}
    cache.set(key, counts, UNREAD_CACHE_SECONDS)
    return counts


# --- telling the open chat apps -------------------------------------------------------


def _on_commit_update(message: Message) -> None:
    conversation = message.conversation
    readers = _readers(conversation)
    transaction.on_commit(lambda: _broadcast(conversation.pk, message.pk, readers, new=False))


def _after_change(conversation_id: int, message_id: int, readers: "Iterable[int]", *, new: bool) -> None:
    readers = list(readers)
    clear_unread(*readers)
    _broadcast(conversation_id, message_id, readers, new=new)


def _broadcast(conversation_id: int, message_id: int, readers: "Iterable[int]", *, new: bool) -> None:
    """Best effort: a channel layer that's down never fails the change (the
    next page load shows it)."""
    try:
        layer = get_channel_layer()
        if layer is None:
            return
        for user_id in set(readers):
            async_to_sync(layer.group_send)(
                f"chat_user_{user_id}",
                {"type": "chat.change", "conversation": conversation_id, "message": message_id, "new": new},
            )
    except Exception:  # noqa: BLE001 - live updates are a nicety, never a failure
        logger.warning("conversations: live update failed", exc_info=True)
