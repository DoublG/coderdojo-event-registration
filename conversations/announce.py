"""Telling people about new chat messages by mail (DATA_MODEL_MESSAGES.md
§32, decision 15).

Every message writes a `Delivery` per person who must be told (the family
for the team's messages, each team member for the family's). Two jobs work
from them:

- `announce_due` (beat, every minute, `periodic`): the deliveries that waited
  `MESSAGES_MAIL_DELAY_MINUTES`. Per person and chat: read on the site in the
  meantime → nothing; chat muted → not notified; once a day → tonight's
  summary; otherwise one mail with every message still unread. The mail goes
  through `send()` in the `messages` category, so an account that switched
  it off gets a `suppressed` row, which the team then sees as "Not
  notified".
- `send_daily_summaries` (beat, 18:00, default queue): one mail per person
  with every message waiting for the summary, grouped by chat.

Each mail has an idempotency key, so a job that runs twice mails nobody twice.
"""

import logging
from collections import defaultdict
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from mailing.categories import MailCategory
from mailing.models import EmailMessage
from mailing.services import send

from .models import ChatSettings, Conversation, Delivery, Mention, Message, Participant, Side
from .replies import reply_address_for_chat

logger = logging.getLogger(__name__)


def _chat_url(conversation: Conversation) -> str:
    return settings.SITE_URL + reverse("chat_conversation", args=[conversation.pk])


def _title_for(conversation: Conversation, user: User) -> str:
    """The chat's name for `user`: the dojo for the family, the family for
    the team, `#channel` or the other members for a team chat."""
    if conversation.is_team_chat or conversation.is_group:
        from .queries import chat_title

        return chat_title(conversation, user, Side.TEAM)
    if conversation.family_id == user.pk:
        return conversation.dojo.name
    family = conversation.family
    return (family.get_full_name() or family.get_username()) if family else ""


def _message_lines(messages: list[Message]) -> list[dict[str, object]]:
    return [{"author": m.author_name, "text": m.body, "time": m.created_at} for m in messages]


def _frequencies(user_ids: set[int]) -> dict[int, str]:
    return dict(ChatSettings.objects.filter(user_id__in=user_ids).values_list("user_id", "mail_frequency"))


def _participants(pairs: set[tuple[int, int]]) -> dict[tuple[int, int], Participant]:
    if not pairs:
        return {}
    conversation_ids = {c for c, _u in pairs}
    user_ids = {u for _c, u in pairs}
    rows = Participant.objects.filter(conversation_id__in=conversation_ids, user_id__in=user_ids)
    return {(p.conversation_id, p.user_id): p for p in rows}


def _decide(deliveries: list[Delivery], outcome: str, now: datetime, mail: EmailMessage | None = None) -> None:
    Delivery.objects.filter(pk__in=[d.pk for d in deliveries]).update(outcome=outcome, decided_at=now, mail=mail)


def announce_due(now: datetime | None = None) -> int:
    """Handle every delivery that waited long enough; returns how many mails
    were queued."""
    now = now or timezone.now()
    cutoff = now - timedelta(minutes=settings.MESSAGES_MAIL_DELAY_MINUTES)
    due = list(
        Delivery.objects.filter(outcome=Delivery.PENDING, created_at__lte=cutoff)
        .select_related("user", "message__conversation__dojo", "message__conversation__family")
        .order_by("message__created_at", "pk")
    )
    groups: dict[tuple[int, int], list[Delivery]] = defaultdict(list)
    for delivery in due:
        # 0: a visitor chat's visitor, who has no account (`_announce_to_visitor`).
        groups[(delivery.message.conversation_id, delivery.user_id or 0)].append(delivery)
    participants = _participants(set(groups))
    frequencies = _frequencies({user_id for _c, user_id in groups})
    mailed = 0
    for (conversation_id, user_id), deliveries in groups.items():
        try:
            with transaction.atomic():
                mailed += _announce(deliveries, participants.get((conversation_id, user_id)), frequencies, now)
        except Exception:
            logger.exception("conversations: announcing chat %s to %s failed", conversation_id, user_id)
    return mailed


def _announce(
    deliveries: list[Delivery], participant: Participant | None, frequencies: dict[int, str], now: datetime
) -> int:
    """One person's due deliveries in one chat: decided without a mail
    (`_settled_without_mail`), or mailed together."""
    user = deliveries[0].user
    conversation = deliveries[0].message.conversation
    if user is None:
        return _announce_to_visitor(deliveries, now)
    left = _settled_without_mail(deliveries, participant, frequencies, now)
    if not left:
        return 0
    messages = [d.message for d in left if not d.message.is_deleted]
    if not messages:
        _decide(left, Delivery.READ, now)
        return 0
    category, template = _mail_kind(conversation)
    reply_to = reply_address_for_chat(user, conversation)
    mail = send(
        user,
        category,
        template,
        {
            "reply_by_mail": bool(reply_to),
            "dojo_name": conversation.dojo.name,
            "chat_title": _title_for(conversation, user),
            "from_team": messages[0].side == Side.TEAM,
            "messages": _message_lines(messages),
            "chat_url": _chat_url(conversation),
            "settings_url": settings.SITE_URL + reverse("chat_settings"),
        },
        idempotency_key=f"chat:{conversation.pk}:{user.pk}:{left[0].pk}",
        dojo=conversation.dojo,
        reply_to=reply_to,
    )
    _decide(left, Delivery.MAILED, now, mail)
    return int(mail.status == EmailMessage.Status.PENDING)


def _settled_without_mail(
    deliveries: list[Delivery], participant: Participant | None, frequencies: dict[int, str], now: datetime
) -> list[Delivery]:
    """Decides what needs no mail (read in time, muted, pushed, in tonight's
    summary) and returns what's left to mail."""
    user = deliveries[0].user
    conversation = deliveries[0].message.conversation
    latest = max(d.message.created_at for d in deliveries)
    if participant is not None and participant.last_read_at is not None and participant.last_read_at >= latest:
        _decide(deliveries, Delivery.READ, now)
        return []
    if participant is not None and participant.is_muted(now):
        # A mention reaches them even in a muted chat.
        if not Mention.objects.filter(user=user, message__in=[d.message_id for d in deliveries]).exists():
            _decide(deliveries, Delivery.NOT_NOTIFIED, now)
            return []
    # A push reached one of their devices: mail is only the fallback.
    pushed = [d for d in deliveries if d.pushed_at is not None]
    if pushed:
        _decide(pushed, Delivery.PUSHED, now)
        deliveries = [d for d in deliveries if d.pushed_at is None]
    # Announcements are the dojo's news: no summary, the news choice and dojo mute apply.
    daily = user is not None and frequencies.get(user.pk, ChatSettings.EACH) == ChatSettings.DAILY
    if deliveries and daily and conversation.kind != Conversation.ANNOUNCEMENTS:
        _decide(deliveries, Delivery.SUMMARY, now)
        return []
    return deliveries


def _mail_kind(conversation: Conversation) -> tuple[str, str]:
    """(mail category, template) for a chat's mail."""
    if conversation.kind == Conversation.ANNOUNCEMENTS:
        return MailCategory.DOJO_NEWS, "chat_announcements"
    if conversation.is_group:
        return MailCategory.MESSAGES, "chat_group_messages"
    if conversation.is_team_chat:
        return MailCategory.MESSAGES, "chat_team_messages"
    return MailCategory.MESSAGES, "chat_messages"


def _announce_to_visitor(deliveries: list[Delivery], now: datetime) -> int:
    """The team answered a visitor chat: one mail with what waited, at the
    visitor's address (`visitors.mail_answers`), unless they stopped the
    mails or the team blocked the address since."""
    from .visitors import mail_answers

    conversation = deliveries[0].message.conversation
    if conversation.visitor_stopped_at or conversation.visitor_blocked_at or not conversation.visitor_email:
        _decide(deliveries, Delivery.NOT_NOTIFIED, now)
        return 0
    messages = [d.message for d in deliveries if not d.message.is_deleted]
    if not messages:
        _decide(deliveries, Delivery.READ, now)
        return 0
    mail = mail_answers(conversation, messages, f"chat:{conversation.pk}:visitor:{deliveries[0].pk}")
    _decide(deliveries, Delivery.MAILED, now, mail)
    return int(mail.status == EmailMessage.Status.PENDING)


def send_daily_summaries(now: datetime | None = None) -> int:
    """The 18:00 summary: one mail per person with what waited for it."""
    now = now or timezone.now()
    waiting = list(
        Delivery.objects.filter(outcome=Delivery.SUMMARY, user__isnull=False)
        .select_related("user", "message__conversation__dojo", "message__conversation__family")
        .order_by("message__created_at", "pk")
    )
    by_user: dict[int, list[Delivery]] = defaultdict(list)
    for delivery in waiting:
        by_user[delivery.user_id or 0].append(delivery)
    pairs = {(d.message.conversation_id, d.user_id or 0) for d in waiting}
    participants = _participants(pairs)
    mailed = 0
    for user_id, deliveries in by_user.items():
        try:
            with transaction.atomic():
                mailed += _summarise(deliveries, participants, now)
        except Exception:
            logger.exception("conversations: the daily summary for %s failed", user_id)
    return mailed


def _summarise(deliveries: list[Delivery], participants: dict[tuple[int, int], Participant], now: datetime) -> int:
    user = deliveries[0].user
    if user is None:  # never: a visitor's answers aren't kept for a summary
        return 0
    unread: dict[int, list[Delivery]] = defaultdict(list)
    already_read = []
    for delivery in deliveries:
        participant = participants.get((delivery.message.conversation_id, user.pk))
        read_at = participant.last_read_at if participant else None
        if delivery.message.is_deleted or (read_at is not None and read_at >= delivery.message.created_at):
            already_read.append(delivery)
        else:
            unread[delivery.message.conversation_id].append(delivery)
    _decide(already_read, Delivery.READ, now)
    if not unread:
        return 0
    chats = []
    for items in unread.values():
        conversation = items[0].message.conversation
        chats.append(
            {
                "title": _title_for(conversation, user),
                "dojo_name": conversation.dojo.name,
                "messages": _message_lines([d.message for d in items]),
                "chat_url": _chat_url(conversation),
            }
        )
    mail = send(
        user,
        MailCategory.MESSAGES,
        "chat_summary",
        {"chats": chats, "settings_url": settings.SITE_URL + reverse("chat_settings")},
        idempotency_key=f"chat-summary:{user.pk}:{timezone.localdate(now).isoformat()}",
    )
    _decide([d for items in unread.values() for d in items], Delivery.MAILED, now, mail)
    return int(mail.status == EmailMessage.Status.PENDING)
