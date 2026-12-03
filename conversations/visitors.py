"""Messages from visitors without an account (DATA_MODEL_MESSAGES.md §32,
decision 21): someone writes to a dojo from its page, confirms the message
from their mailbox, and it lands in the dojo's chat inbox as a **visitor
chat** (`Conversation.VISITOR_CHAT`), read and answered by the whole team
like a family's dojo chat. The visitor gets the team's answers by email
(`conversations.announce`, after the same delay as any chat mail) and answers
by email (`conversations.replies`, token kind "v").

Spam is kept out without a third party:
- nothing reaches the dojo before the visitor clicked the link in the
  confirmation mail, from a page with a button (a mail scanner that follows
  links confirms nothing);
- at most `LIMIT_PER_CLIENT` confirmation mails per client address and
  `LIMIT_PER_EMAIL` per email address an hour (counted in the cache under a
  hash, never the address itself);
- at most `settings.MESSAGES_VISITOR_CHATS_PER_DAY` new visitor chats per
  dojo a day, counted when a message is confirmed, so someone who only
  sends forms can't use up a dojo's allowance;
- the team can block an address: the chat turns read-only and nothing more
  from that address reaches the dojo, without the visitor being told.

A visitor can stop the mails (`stop_mail`, a link in every answer); writing
again starts them again."""

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.db import transaction
from django.http import HttpRequest
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from dojos.models import Dojo
from mailing.services import send_to_address

from . import reply_tokens
from .models import Conversation, Delivery, Message, Side, VisitorRequest

if TYPE_CHECKING:
    from accounts.models import User
    from mailing.models import EmailMessage

REQUEST_HOURS = 48
WINDOW_SECONDS = 3600
LIMIT_PER_CLIENT = 5
LIMIT_PER_EMAIL = 3
STOP_SALT = "conversations.visitor-stop"


class VisitorError(Exception):
    """Why a visitor's message can't be sent or confirmed, for the visitor."""


def client_address(request: HttpRequest) -> str:
    """The visitor's address as our own proxy saw it: the last entry of
    X-Forwarded-For (the ones before it are whatever the client sent)."""
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return forwarded.split(",")[-1].strip() or request.META.get("REMOTE_ADDR", "")


def _hash(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()


def _limit_key(kind: str, value: str) -> str:
    return f"visitor-chat:{kind}:{_hash(value)[:32]}"


def _over_limit(counts: list[tuple[str, int]]) -> bool:
    """Whether any of these counters already reached its limit; if none did,
    each counts one more. With the cache down the limits are off (the
    confirmation mail still stands between a form and the dojo)."""
    try:
        if any(int(cache.get(key) or 0) >= limit for key, limit in counts):
            return True
        for key, _limit in counts:
            if cache.add(key, 1, WINDOW_SECONDS):
                continue
            try:
                cache.incr(key)
            except ValueError:  # expired between the two calls
                cache.set(key, 1, WINDOW_SECONDS)
    except (TypeError, ValueError):
        return False
    return False


def visitor_chat(dojo: Dojo, email: str) -> Conversation | None:
    return Conversation.objects.filter(
        dojo=dojo, kind=Conversation.VISITOR_CHAT, visitor_email=email.strip().lower()
    ).first()


# --- writing to a dojo -------------------------------------------------------


def request_message(
    dojo: Dojo, *, name: str, email: str, body: str, language: str, client: str, now: datetime | None = None
) -> VisitorRequest | None:
    """A visitor wrote `body` to `dojo` from its page: kept until they
    confirm it, with the confirmation mail queued. None, and no mail, for an
    address the dojo's team blocked (the visitor sees the same page)."""
    from .services import _clean_body

    now = now or timezone.now()
    if not Dojo.objects.public().filter(pk=dojo.pk).exists():
        raise VisitorError(_("This dojo can't receive messages right now."))
    body = _clean_body(body)
    email = email.strip().lower()
    name = " ".join(name.split())[:100]
    if _over_limit(
        [(_limit_key("client", client or "unknown"), LIMIT_PER_CLIENT), (_limit_key("email", email), LIMIT_PER_EMAIL)]
    ):
        raise VisitorError(_("Too many messages for now: please try again in an hour."))
    existing = visitor_chat(dojo, email)
    if existing is not None and existing.visitor_blocked_at is not None:
        return None
    token = secrets.token_urlsafe(32)
    request = VisitorRequest.objects.create(
        dojo=dojo, name=name, email=email, language=language, body=body, token_hash=_hash(token), created_at=now
    )
    send_to_address(
        email,
        "chat_visitor_confirm",
        {
            "dojo_name": dojo.name,
            "message": body,
            "confirm_url": settings.SITE_URL + reverse("chat_visitor_confirm", args=[token]),
            "hours": REQUEST_HOURS,
        },
        language=language,
        name=name,
    )
    return request


def pending_request(token: str, now: datetime | None = None) -> VisitorRequest | None:
    """The request a confirmation link names, while it's still valid."""
    since = (now or timezone.now()) - timedelta(hours=REQUEST_HOURS)
    return VisitorRequest.objects.select_related("dojo").filter(token_hash=_hash(token), created_at__gte=since).first()


def confirm(token: str, now: datetime | None = None) -> Conversation | None:
    """The visitor clicked the link in the confirmation mail: their message
    lands in the dojo's visitor chat with them (made on first use), and the
    request is gone. None when the address is blocked (nothing is posted;
    the visitor sees the same page)."""
    now = now or timezone.now()
    with transaction.atomic():
        request = (
            VisitorRequest.objects.select_for_update()
            .select_related("dojo")
            .filter(token_hash=_hash(token), created_at__gte=now - timedelta(hours=REQUEST_HOURS))
            .first()
        )
        if request is None:
            raise VisitorError(_("This link has expired or was already used. Write your message again."))
        dojo = request.dojo
        if not Dojo.objects.public().filter(pk=dojo.pk).exists():
            raise VisitorError(_("This dojo can't receive messages right now."))
        conversation = visitor_chat(dojo, request.email)
        if conversation is not None and conversation.visitor_blocked_at is not None:
            request.delete()
            return None
        if conversation is None:
            if _new_chats_today(dojo, now) >= settings.MESSAGES_VISITOR_CHATS_PER_DAY:
                raise VisitorError(
                    _("%(dojo)s got a lot of messages today. Please try this link again tomorrow.")
                    % {"dojo": dojo.name}
                )
            conversation = Conversation.objects.create(
                dojo=dojo,
                kind=Conversation.VISITOR_CHAT,
                visitor_email=request.email,
                visitor_name=request.name,
                visitor_language=request.language,
                created_at=now,
            )
        else:
            # Writing again: the latest name and language, and mail again.
            conversation.visitor_name = request.name
            conversation.visitor_language = request.language
            conversation.visitor_stopped_at = None
            conversation.save(update_fields=["visitor_name", "visitor_language", "visitor_stopped_at"])
        write_from_visitor(conversation, request.body, now=now)
        request.delete()
    return conversation


def _new_chats_today(dojo: Dojo, now: datetime) -> int:
    start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return Conversation.objects.filter(dojo=dojo, kind=Conversation.VISITOR_CHAT, created_at__gte=start).count()


def write_from_visitor(
    conversation: Conversation,
    body: str,
    *,
    by_email: bool = False,
    mail: "EmailMessage | None" = None,
    dropped: int = 0,
    now: datetime | None = None,
) -> Message:
    """The visitor's message in their chat (confirmed from the form, or a
    reply by email): the team is told as for a family's message."""
    from .services import ConversationError, _clean_body, _deliver

    now = now or timezone.now()
    body = _clean_body(body)
    with transaction.atomic():
        conversation = Conversation.objects.select_for_update().select_related("dojo").get(pk=conversation.pk)
        if conversation.kind != Conversation.VISITOR_CHAT or conversation.is_closed:
            raise ConversationError(_("This chat is closed."))
        message = Message.objects.create(
            conversation=conversation,
            author=None,
            side=Side.FAMILY,
            author_name=conversation.visitor_name,
            body=body,
            by_email=by_email,
            in_reply_to_mail=mail,
            attachments_dropped=dropped,
            created_at=now,
        )
        _deliver(conversation, message, None, Side.FAMILY, now)
    return message


# --- the team's side ------------------------------------------------------------


def block(conversation: Conversation, by: "User", now: datetime | None = None) -> None:
    """The team blocks the visitor's address: the chat is read-only, nothing
    more from that address reaches the dojo, and no answer still waiting is
    mailed. The visitor isn't told."""
    if conversation.kind != Conversation.VISITOR_CHAT:
        raise VisitorError(_("Only a visitor's chat can be blocked."))
    now = now or timezone.now()
    with transaction.atomic():
        Conversation.objects.filter(pk=conversation.pk).update(visitor_blocked_at=now, needs_answer=False)
        _stop_pending(conversation, now)
    conversation.visitor_blocked_at, conversation.needs_answer = now, False


def unblock(conversation: Conversation) -> None:
    Conversation.objects.filter(pk=conversation.pk, kind=Conversation.VISITOR_CHAT).update(visitor_blocked_at=None)
    conversation.visitor_blocked_at = None


def _stop_pending(conversation: Conversation, now: datetime) -> None:
    Delivery.objects.filter(
        message__conversation=conversation, user__isnull=True, outcome__in=[Delivery.PENDING, Delivery.SUMMARY]
    ).update(outcome=Delivery.NOT_NOTIFIED, decided_at=now)


# --- mail to the visitor ------------------------------------------------------------


def stop_token(conversation: Conversation) -> str:
    return signing.dumps([conversation.pk, _hash(conversation.visitor_email or "")[:16]], salt=STOP_SALT)


def chat_for_stop_token(token: str) -> Conversation | None:
    try:
        pk, address = signing.loads(token, salt=STOP_SALT)
    except (signing.BadSignature, ValueError, TypeError):
        return None
    conversation = Conversation.objects.filter(pk=pk, kind=Conversation.VISITOR_CHAT).select_related("dojo").first()
    if conversation is None or _hash(conversation.visitor_email or "")[:16] != address:
        return None
    return conversation


def stop_mail(conversation: Conversation, now: datetime | None = None) -> None:
    """The visitor wants no more mail from this chat (until they write again)."""
    now = now or timezone.now()
    with transaction.atomic():
        Conversation.objects.filter(pk=conversation.pk).update(visitor_stopped_at=now)
        _stop_pending(conversation, now)
    conversation.visitor_stopped_at = now


def reply_address(conversation: Conversation) -> str:
    """Where the visitor's answers by email go: this chat, as the visitor."""
    return reply_tokens.address(reply_tokens.VISITOR, conversation.pk, 0)


def mail_answers(conversation: Conversation, messages: list[Message], key: str) -> "EmailMessage":
    """The team's answers to the visitor, by mail (`announce`)."""
    reply_to = reply_address(conversation)
    return send_to_address(
        conversation.visitor_email or "",
        "chat_visitor_messages",
        {
            "dojo_name": conversation.dojo.name,
            "messages": [{"author": m.author_name, "text": m.body, "time": m.created_at} for m in messages],
            "reply_by_mail": bool(reply_to),
            "dojo_url": settings.SITE_URL + reverse("dojo_detail", args=[conversation.dojo_id]),
            "write_url": settings.SITE_URL + reverse("chat_visitor_write", args=[conversation.dojo_id]),
            "stop_url": settings.SITE_URL + reverse("chat_visitor_stop", args=[stop_token(conversation)]),
        },
        language=conversation.visitor_language,
        name=conversation.visitor_name,
        reply_to=reply_to,
        idempotency_key=key,
    )
