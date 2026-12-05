"""A chat's timeline: a page of messages with the family's mail tiles between them, a thread, the pinned messages, and what a message can be about."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _lazy

from accounts.models import User
from mailing.models import EmailMessage

from ..models import Conversation, Message
from .bubbles import Bubble, bubbles
from .lists import PAGE_SIZE


@dataclass
class MailTile:
    """A mail the family got about the dojo, in its dojo chat: a record of
    what went out and whether it arrived, never the mail's text (it holds the
    family's own links)."""

    mail: EmailMessage
    kind: str

    is_mail = True

    @property
    def when(self) -> datetime:
        return self.mail.sent_at or self.mail.created_at

    @property
    def undeliverable(self) -> bool:
        return self.mail.status in {EmailMessage.Status.BOUNCED, EmailMessage.Status.FAILED}


# What a tile calls each kind of mail; anything else in a tile category is named by its category.
MAIL_KINDS = {
    "registration_confirmed": _lazy("Booking confirmed"),
    "registration_waitlisted": _lazy("On the waiting list"),
    "waitlist_promoted": _lazy("A place came free"),
    "place_removed": _lazy("Place cancelled by the dojo"),
    "session_reminder": _lazy("Reminder"),
    "new_sessions_at_dojo": _lazy("New sessions"),
    "dojo_message": _lazy("News from the dojo"),
    "session_venue_changed": _lazy("Session changed"),
    "session_time_changed": _lazy("Session changed"),
    "session_places_changed": _lazy("Session changed"),
    "session_cancelled": _lazy("Session cancelled"),
    "session_message": _lazy("About a session"),
}

TILE_CATEGORIES = ("registration", "reminder", "dojo_news")


def mail_tiles(
    conversation: Conversation, since: datetime | None = None, until: datetime | None = None
) -> list[MailTile]:
    """The family's mails about the dojo since `since` (all of them when
    None): sent, bounced or failed ones, never a suppressed one (that would
    show the family's preferences), a test, account mail or the chat's own
    mails (`chat_*`: their message is already in the chat)."""
    if conversation.kind != Conversation.DOJO_CHAT or conversation.family_id is None:
        return []
    mails = (
        EmailMessage.objects.filter(
            user_id=conversation.family_id,
            dojo_id=conversation.dojo_id,
            category__in=TILE_CATEGORIES,
            status__in=[EmailMessage.Status.SENT, EmailMessage.Status.BOUNCED, EmailMessage.Status.FAILED],
            is_test=False,
        )
        .exclude(template_key__startswith="chat_")
        .select_related(None)
        .only("pk", "subject", "category", "template_key", "status", "sent_at", "created_at")
    )
    if since is not None:
        mails = mails.filter(created_at__gte=since)
    if until is not None:
        mails = mails.filter(created_at__lt=until)
    return [
        MailTile(mail=mail, kind=str(MAIL_KINDS.get(mail.template_key) or mail.get_category_display()))
        for mail in mails.order_by("created_at")[:PAGE_SIZE]
    ]


def timeline(conversation: Conversation, viewer: User, side: str, before: int | None = None) -> tuple[list[Any], bool]:
    """The newest `PAGE_SIZE` messages before message id `before` (oldest
    first), as bubbles for `viewer` on `side`, and whether older ones exist.
    A dojo chat has the family's mails about the dojo in between, as tiles:
    those since the oldest message shown, and all the older ones once the
    first message is shown."""
    messages = conversation.messages.select_related("reply_to", "about_ninja", "about_event").filter(
        Q(thread_root__isnull=True) | Q(also_to_channel=True), send_at__isnull=True
    )
    if before is not None:
        messages = messages.filter(pk__lt=before)
    page = list(messages.order_by("-created_at", "-pk")[: PAGE_SIZE + 1])
    has_more = len(page) > PAGE_SIZE
    page = list(reversed(page[:PAGE_SIZE]))
    items: list[Any] = bubbles(conversation, page, viewer, side)
    if conversation.kind == Conversation.DOJO_CHAT:
        # This page's span: from its oldest message (or the very start) up to
        # the message the next page starts at (or now).
        since = page[0].created_at if (has_more and page) else None
        until = None
        if before is not None:
            until = Message.objects.filter(pk=before).values_list("created_at", flat=True).first()
        items = sorted([*items, *mail_tiles(conversation, since, until)], key=lambda item: item.when)
    return items, has_more


def thread(conversation: Conversation, root: Message, viewer: User, side: str) -> list[Bubble]:
    """A thread: its first message, then every reply, oldest first."""
    replies = list(
        root.thread_replies.filter(send_at__isnull=True)
        .select_related("reply_to", "about_event")
        .order_by("created_at", "pk")
    )
    return bubbles(conversation, [root, *replies], viewer, side)


def pinned(conversation: Conversation) -> list[Message]:
    """A team chat's pinned messages, newest pin first."""
    if not conversation.is_team_chat:
        return []
    return list(
        conversation.messages.filter(pinned_at__isnull=False, deleted_at__isnull=True, send_at__isnull=True).order_by(
            "-pinned_at"
        )
    )


def about_choices(conversation: Conversation) -> dict[str, Any]:
    """What a message in this chat can be about: the family's children and
    the dojo's upcoming sessions."""
    from accounts.models import Ninja
    from events.models import Event

    children = (
        list(Ninja.objects.of_guardian(conversation.family).order_by("name"))
        if conversation.family is not None
        else []
    )
    sessions = list(
        Event.objects.listed()
        .filter(dojo=conversation.dojo, start_time__gte=timezone.now())
        .order_by("start_time")[:10]
    )
    return {"children": children, "sessions": sessions}
