"""Reading, marking done, muting and reporting a chat; someone's own mail frequency, pins and archive."""

from datetime import datetime

from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts.models import User

from ..models import ChatSettings, Conversation, Delivery, Participant
from . import live
from .base import MAX_LENGTH, MUTE_CHOICES, ConversationError
from .unread import clear_unread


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
    # The other side's ticks turn blue. Only they see this read: in a dojo's
    # Announcements the families never see each other, so a family reading
    # tells the team, not every other family (a team chat has one side, and
    # there every member sees who read).
    others_rows = conversation.participants.exclude(user=user)
    if not conversation.is_team_chat:
        others_rows = others_rows.exclude(side=side)
    others = list(others_rows.values_list("user_id", flat=True))
    last = conversation.messages.filter(send_at__isnull=True).order_by("-created_at", "-pk").first()
    if last is not None and others:
        transaction.on_commit(lambda: live._broadcast(conversation.pk, last.pk, others, new=False))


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
    """`user` reports the chat to the organisation, which reads it on its
    Reported chats page. Its admins get a notification."""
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


MAX_PINNED_CHATS = 3


def pin_chat(conversation: Conversation, user: User, side: str) -> bool:
    """Pin a chat on top of `user`'s list (at most MAX_PINNED_CHATS), or
    unpin it. Returns whether it's pinned now."""
    participant, _created = Participant.objects.get_or_create(
        conversation=conversation, user=user, defaults={"side": side}
    )
    if participant.pinned:
        participant.pinned = False
    else:
        if Participant.objects.filter(user=user, pinned=True).count() >= MAX_PINNED_CHATS:
            raise ConversationError(
                _("You can pin at most %(count)s chats: unpin one first.") % {"count": MAX_PINNED_CHATS}
            )
        participant.pinned = True
        participant.archived = False
    participant.save(update_fields=["pinned", "archived"])
    return participant.pinned


def archive_chat(conversation: Conversation, user: User, side: str) -> bool:
    """Move a chat out of `user`'s list (until a new message comes in), or
    back. Returns whether it's archived now."""
    participant, _created = Participant.objects.get_or_create(
        conversation=conversation, user=user, defaults={"side": side}
    )
    participant.archived = not participant.archived
    if participant.archived:
        participant.pinned = False
    participant.save(update_fields=["archived", "pinned"])
    return participant.archived
