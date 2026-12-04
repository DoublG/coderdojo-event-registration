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

import asyncio
import logging
import os
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts.models import Ninja, User
from dojos.models import Dojo
from events.models import Event

from . import access, push
from .models import (
    Attachment,
    ChatSettings,
    Conversation,
    Delivery,
    Mention,
    Message,
    Participant,
    Poll,
    PollOption,
    PollVote,
    PushSubscription,
    Reaction,
    SavedMessage,
    Side,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from django.core.files import File
    from django.core.files.uploadedfile import UploadedFile
    from django.db.models import QuerySet

    from mailing.models import EmailMessage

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
    """Families the team wrote to first today: in their dojo chat, or through
    a picked announcement group."""
    start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    in_chats = Message.objects.filter(
        conversation__dojo=dojo, side=Side.TEAM, first_contact=True, created_at__gte=start
    ).count()
    in_groups = Delivery.objects.filter(
        message__conversation__dojo=dojo, first_contact=True, created_at__gte=start
    ).count()
    return in_chats + in_groups


def _not_heard_recently(dojo: Dojo, user_ids: list[int], now: datetime) -> set[int]:
    """Of `user_ids`, the families that haven't heard from the dojo (or
    written to it) in FIRST_CONTACT_DAYS."""
    since = now - timedelta(days=FIRST_CONTACT_DAYS)
    heard = set(
        Delivery.objects.filter(
            user_id__in=user_ids, message__conversation__dojo=dojo, created_at__gte=since
        ).values_list("user_id", flat=True)
    ) | set(
        Message.objects.filter(author_id__in=user_ids, conversation__dojo=dojo, created_at__gte=since).values_list(
            "author_id", flat=True
        )
    )
    return set(user_ids) - heard


def _check_first_contacts(conversation: Conversation, now: datetime) -> None:
    sync_members(conversation, now=now)
    new = _not_heard_recently(conversation.dojo, list(group_families(conversation).values_list("pk", flat=True)), now)
    if new and _first_contacts_today(conversation.dojo, now) + len(new) > settings.MESSAGES_TEAM_FIRST_PER_DAY:
        raise ConversationError(
            _(
                "This would make your dojo write first to more than %(count)s families today, the most for one "
                "day. Answering families is never limited; for news to many families, use the Mail page."
            )
            % {"count": settings.MESSAGES_TEAM_FIRST_PER_DAY}
        )


def _check_announcements_today(conversation: Conversation, when: datetime) -> None:
    day = timezone.localtime(when).replace(hour=0, minute=0, second=0, microsecond=0)
    posted = conversation.messages.filter(
        created_at__gte=day, created_at__lt=day + timedelta(days=1), deleted_at__isnull=True
    ).count()
    if posted >= settings.MESSAGES_ANNOUNCEMENTS_PER_DAY:
        raise ConversationError(
            _("Announcements take at most %(count)s messages a day. For more news, use the Mail page.")
            % {"count": settings.MESSAGES_ANNOUNCEMENTS_PER_DAY}
        )


def _check_answers(conversation: Conversation, answers: Message, author: User) -> None:
    """A family's private answer: from its own dojo chat, to a message of
    Announcements or a group of the same dojo that it reads."""
    group = answers.conversation
    if (
        conversation.kind != Conversation.DOJO_CHAT
        or conversation.family_id != author.pk
        or not group.is_group
        or group.dojo_id != conversation.dojo_id
        or not group.participants.filter(user=author, side=Side.FAMILY).exists()
    ):
        raise ConversationError(_("You can only answer a message from this dojo's announcements."))


def write(
    conversation: Conversation,
    author: User,
    body: str,
    *,
    side: str,
    reply_to: Message | None = None,
    about_ninja: Ninja | None = None,
    about_event: Event | None = None,
    thread_root: Message | None = None,
    also_to_channel: bool = False,
    send_at: datetime | None = None,
    attachment: "UploadedFile | None" = None,
    answers: Message | None = None,
    now: datetime | None = None,
) -> Message:
    """`author` writes `body` in `conversation` on `side` (the caller got the
    side from `access`, so it's theirs). Saves the message, marks the chat
    read for the author, records who must be told (`Delivery`) and tells the
    other side: the team's bell for a family's message, a mail job for
    everyone (see `conversations.announce`)."""
    now = now or timezone.now()
    body = _checked_body(
        conversation,
        author,
        body,
        side=side,
        reply_to=reply_to,
        about_ninja=about_ninja,
        about_event=about_event,
        thread_root=thread_root,
        send_at=send_at,
        attachment=attachment,
        answers=answers,
        now=now,
    )
    with transaction.atomic():
        # One writer at a time per chat: the first-contact count and the
        # needs-answer flag stay right when two people send at once.
        conversation = (
            Conversation.objects.select_for_update().select_related("dojo", "family").get(pk=conversation.pk)
        )
        first_contact = False
        if side == Side.TEAM and conversation.kind == Conversation.DOJO_CHAT and _is_first_contact(conversation, now):
            if _first_contacts_today(conversation.dojo, now) >= settings.MESSAGES_TEAM_FIRST_PER_DAY:
                raise ConversationError(
                    _(
                        "Your dojo already wrote first to %(count)s families today, the most for one day. "
                        "Answering families is never limited; for news to many families, use the Mail page."
                    )
                    % {"count": settings.MESSAGES_TEAM_FIRST_PER_DAY}
                )
            first_contact = True
        if conversation.kind == Conversation.ANNOUNCEMENTS:
            _check_announcements_today(conversation, send_at or now)
        if conversation.kind == Conversation.ANNOUNCEMENT_GROUP and conversation.follows == Conversation.MANUAL:
            _check_first_contacts(conversation, now)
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
            thread_root=thread_root,
            answers=answers,
            also_to_channel=also_to_channel and thread_root is not None,
            send_at=send_at,
            created_at=send_at or now,
        )
        if attachment is not None:
            _attach(message, attachment)
        if send_at is not None:
            # Only its author sees it until publish_due sends it.
            return message
        _deliver(conversation, message, author, side, now)
    return message


def post_email_reply(
    conversation: Conversation,
    author: User,
    body: str,
    *,
    side: str,
    mail: "EmailMessage | None" = None,
    dropped: int = 0,
) -> Message:
    """`author` answered a mail by email (`conversations.replies`, which
    checked the sender and their access): posted like any message, marked
    "By email", with the mail it answers and how many files weren't kept."""
    with transaction.atomic():
        message = write(conversation, author, body, side=side)
        message.by_email = True
        message.in_reply_to_mail = mail
        message.attachments_dropped = dropped
        message.save(update_fields=["by_email", "in_reply_to_mail", "attachments_dropped"])
    return message


def _checked_body(
    conversation: Conversation,
    author: User,
    body: str,
    *,
    side: str,
    reply_to: Message | None,
    about_ninja: Ninja | None,
    about_event: Event | None,
    thread_root: Message | None,
    send_at: datetime | None,
    attachment: "UploadedFile | None",
    answers: Message | None,
    now: datetime,
) -> str:
    """Every rule a new message meets before it's stored; the cleaned text."""
    body = _checked_text(conversation, body, attachment)
    _check_who_posts(conversation, side, about_ninja)
    if answers is not None:
        _check_answers(conversation, answers, author)
    _check_reply_and_thread(conversation, reply_to, thread_root)
    _check_about(conversation, about_ninja, about_event)
    if conversation.is_team_chat:
        # Checked now, also for a message sent later: @channel where it isn't allowed.
        mentioned_users(conversation, author, body, list(members(conversation)))
    if send_at is not None:
        _check_send_at(conversation, send_at, now)
    return body


def _checked_text(conversation: Conversation, body: str, attachment: "UploadedFile | None") -> str:
    """The cleaned text; with a file (team chats only) it may be empty."""
    if attachment is None:
        return _clean_body(body)
    if not conversation.is_team_chat:
        raise ConversationError(_("Files can only be shared in team chats."))
    body = (body or "").strip()
    return _clean_body(body) if len(body) > MAX_LENGTH else body


def _check_who_posts(conversation: Conversation, side: str, about_ninja: Ninja | None) -> None:
    """An open chat; in Announcements and groups only the team, never about one child."""
    if (conversation.kind == Conversation.DOJO_CHAT and conversation.family_id is None) or conversation.is_closed:
        raise ConversationError(_("This chat is closed."))
    if conversation.is_group and side != Side.TEAM:
        raise ConversationError(_("Only the dojo's team posts here. Answer privately: it goes to your own chat."))
    if conversation.is_group and about_ninja is not None:
        raise ConversationError(_("A message to many families can't be about one child."))
    if conversation.is_team_chat and about_ninja is not None:
        raise ConversationError(_("A team chat can't be about a child."))


def _check_reply_and_thread(conversation: Conversation, reply_to: Message | None, thread_root: Message | None) -> None:
    if reply_to is not None and reply_to.conversation_id != conversation.pk:
        raise ConversationError(_("You can only quote a message from this chat."))
    if thread_root is not None and (
        not conversation.is_team_chat
        or thread_root.conversation_id != conversation.pk
        or thread_root.thread_root_id is not None
    ):
        raise ConversationError(_("You can only answer in a thread of a message in this team chat."))


def _check_send_at(conversation: Conversation, send_at: datetime, now: datetime) -> None:
    if not (conversation.is_team_chat or conversation.is_group):
        raise ConversationError(_("Only a team chat message can be sent later."))
    if not now + timedelta(minutes=1) <= send_at <= now + timedelta(days=SCHEDULE_MAX_DAYS):
        raise ConversationError(
            _("Pick a time between a minute and %(days)s days from now.") % {"days": SCHEDULE_MAX_DAYS}
        )


def _deliver(conversation: Conversation, message: Message, author: User | None, side: str, now: datetime) -> None:
    """What sending a message does: the chat's last-message time and answer
    state, the author's read marker, who must be told (`Delivery`), the bell,
    mentions, and the live update on commit. `author` is None for a
    visitor's message (`conversations.visitors`)."""
    conversation.last_message_at = now
    conversation.needs_answer = side == Side.FAMILY and conversation.kind in (
        Conversation.DOJO_CHAT,
        Conversation.VISITOR_CHAT,
    )
    conversation.save(update_fields=["last_message_at", "needs_answer"])
    if author is not None:
        Participant.objects.update_or_create(
            conversation=conversation, user=author, defaults={"side": side, "last_read_at": now}
        )
    if conversation.is_group:
        sync_members(conversation, now=now)
    recipients = [r for r in _recipients(conversation, side) if author is None or r.pk != author.pk]
    Delivery.objects.bulk_create(_deliveries(conversation, message, recipients, side, now))
    push.queue(message, [r.pk for r in recipients])
    # A new message brings an archived chat back into the list.
    archived = Participant.objects.filter(conversation=conversation, archived=True)
    (archived.exclude(user=author) if author is not None else archived).update(archived=False)
    _tell_the_team(conversation, message, author, side, recipients)
    readers = _readers(conversation)
    transaction.on_commit(lambda: _after_change(conversation.pk, message.pk, readers, new=True))


def _deliveries(
    conversation: Conversation, message: Message, recipients: list[User], side: str, now: datetime
) -> list[Delivery]:
    """A `Delivery` per person to tell; a picked group's message to a family
    that hadn't heard from the dojo lately is a first contact."""
    first = (
        _not_heard_recently(conversation.dojo, [r.pk for r in recipients], now)
        if conversation.kind == Conversation.ANNOUNCEMENT_GROUP and conversation.follows == Conversation.MANUAL
        else set()
    )
    deliveries = [
        Delivery(message=message, user=recipient, created_at=now, first_contact=recipient.pk in first)
        for recipient in recipients
    ]
    if conversation.is_visitor_chat and side == Side.TEAM and conversation.visitor_stopped_at is None:
        # The visitor has no account: mailed at the chat's address (`announce`).
        deliveries.append(Delivery(message=message, user=None, created_at=now))
    return deliveries


def _tell_the_team(
    conversation: Conversation, message: Message, author: User | None, side: str, recipients: list[User]
) -> None:
    """The bell for a family's (or visitor's) message or a direct message,
    and the mentions in a team chat."""
    if side == Side.FAMILY:
        _ring_the_bell(conversation)
    elif conversation.kind == Conversation.DIRECT and author is not None:
        _ring_for_direct(conversation, author, recipients)
    if conversation.is_team_chat and author is not None:
        _record_mentions(message, conversation, author, recipients)


SCHEDULE_MAX_DAYS = 60
_IMAGE_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}


def _attach(message: Message, upload: "UploadedFile") -> Attachment:
    """Store a team chat file: a PDF as it is, an image rebuilt from its
    pixels alone (no EXIF, GPS position or other metadata). The upload was
    checked by `core.uploads.validate_document_upload` in the form."""
    from core.uploads import BANNER_SIDE, shrink_image

    upload.seek(0)
    head = upload.read(8)
    upload.seek(0)
    name = os.path.basename(upload.name or "file")[:200]
    content_type = next((kind for signature, kind in _IMAGE_TYPES.items() if head.startswith(signature)), "")
    content: File[bytes]
    if content_type:
        shrunk = shrink_image(upload, BANNER_SIDE)
        if shrunk is None:
            raise ConversationError(_("This image couldn't be read. Try another file."))
        content, extension = shrunk
        content_type = "image/png" if extension == "png" else "image/jpeg"
        name = f"{os.path.splitext(name)[0]}.{extension}"
    elif head.startswith(b"%PDF-"):
        content, content_type = upload, "application/pdf"
    else:
        raise ConversationError(_("Only a PDF, JPEG or PNG file can be shared."))
    attachment = Attachment(message=message, name=name, content_type=content_type)
    attachment.file.save(name, content, save=False)
    attachment.size = attachment.file.size
    attachment.save()
    return attachment


def publish_due(now: datetime | None = None) -> int:
    """Send the scheduled messages whose time has come (beat, every minute):
    from then on they're a normal message, written now. A message whose
    author can no longer write in the chat (left the team, the session's
    channel closed) is dropped. Returns how many were sent."""
    now = now or timezone.now()
    sent = 0
    for message_id in Message.objects.filter(send_at__lte=now).values_list("pk", flat=True):
        try:
            with transaction.atomic():
                message = (
                    Message.objects.select_for_update()
                    .select_related("conversation__dojo", "author")
                    .filter(pk=message_id, send_at__isnull=False)
                    .first()
                )
                if message is None:
                    continue
                conversation = (
                    Conversation.objects.select_for_update()
                    .select_related("dojo", "event")
                    .get(pk=message.conversation_id)
                )
                author = message.author
                if author is None or conversation.is_closed or access.side_in(author, conversation) != Side.TEAM:
                    message.delete()
                    continue
                message.send_at = None
                message.created_at = now
                message.save(update_fields=["send_at", "created_at"])
                _deliver(conversation, message, author, Side.TEAM, now)
                sent += 1
        except Exception:
            logger.exception("conversations: sending scheduled message %s failed", message_id)
    return sent


def cancel_scheduled(message: Message, user: User) -> None:
    if message.send_at is None or message.author_id != user.pk:
        raise ConversationError(_("You can only cancel your own messages that haven't been sent yet."))
    message.delete()


def scheduled_for(conversation: Conversation, user: User) -> "QuerySet[Message]":
    """`user`'s own messages waiting to be sent in `conversation`."""
    return conversation.messages.filter(author=user, send_at__isnull=False).order_by("send_at")


def _recipients(conversation: Conversation, side: str) -> list[User]:
    """Who must be told about a message written on `side`: the family for the
    team's, every team member for the family's, the other members in a team
    chat."""
    if conversation.is_team_chat:
        return list(members(conversation))
    if conversation.is_group:
        return list(group_families(conversation))
    if side == Side.TEAM:
        family = conversation.family
        return [family] if family is not None else []
    return list(access.team_members(conversation.dojo))


def _readers(conversation: Conversation) -> list[int]:
    """Everyone who reads `conversation`: its family and the dojo's team, or a
    team chat's members."""
    if conversation.is_team_chat:
        return list(members(conversation).values_list("pk", flat=True))
    team = list(access.team_members(conversation.dojo).values_list("pk", flat=True))
    if conversation.is_group:
        return [*group_families(conversation).values_list("pk", flat=True), *team]
    return [*([conversation.family_id] if conversation.family_id else []), *team]


def mentioned_users(conversation: Conversation, author: User, body: str, members_: list[User]) -> list[User]:
    """Who `body` mentions in a team chat: `@<their name>`, or everyone with
    `@channel` (in #team only its champion may, so it stays rare)."""
    text = body.lower()
    if "@channel" in text and conversation.kind == Conversation.TEAM_CHANNEL:
        may = (
            conversation.follows != Conversation.DOJO_TEAM
            or conversation.dojo.memberships.managers().filter(user=author, role="champion").exists()
        )
        if not may:
            raise ConversationError(_("In #team only the champion can use @channel."))
        return [user for user in members_ if user.pk != author.pk]
    return [
        user
        for user in members_
        if user.pk != author.pk and any(f"@{name}".lower() in text for name in mention_handles(user))
    ]


def mention_handles(user: User) -> list[str]:
    """What `@` can be followed by to mention `user`: their team name and,
    shorter, their first name (two members with that first name are both
    mentioned)."""
    return [name for name in dict.fromkeys([user.team_name, user.first_name]) if name]


def _record_mentions(message: Message, conversation: Conversation, author: User, recipients: list[User]) -> None:
    from notifications.services import notify

    mentioned = mentioned_users(conversation, author, message.body, recipients)
    Mention.objects.bulk_create([Mention(message=message, user=user) for user in mentioned])
    for user in mentioned:
        notify(
            user,
            gettext_lazy("%(name)s mentioned you in %(chat)s"),
            url=reverse("chat_conversation", args=[conversation.pk]),
            dojo=conversation.dojo,
            params={"name": author.team_name, "chat": f"#{conversation.title}" if conversation.title else ""},
        )


def _ring_for_direct(conversation: Conversation, author: User, recipients: list[User]) -> None:
    """A direct message rings each member's bell (once until it's read);
    channels don't, they show their unread count in the chat list."""
    from notifications.services import notify

    for recipient in recipients:
        notify(
            recipient,
            gettext_lazy("New message from %(name)s"),
            url=reverse("chat_conversation", args=[conversation.pk]),
            dojo=conversation.dojo,
            params={"name": author.team_name},
            once_unread=True,
        )


def _ring_the_bell(conversation: Conversation) -> None:
    """The dojo's bell: a family wrote (once until it's read)."""
    from dojos.team import notify_managers

    family = conversation.family
    if conversation.is_visitor_chat:
        name = conversation.visitor_name
    else:
        name = (family.get_full_name() or family.get_username()) if family else ""
    notify_managers(
        conversation.dojo,
        gettext_lazy("New message from %(family)s"),
        url=reverse("chat_conversation", args=[conversation.pk]),
        params={"family": name},
        once_unread=True,
    )


# --- team chats: channels and direct messages ------------------------------------------

TEAM_CHANNEL_TITLE = "team"
MAX_DIRECT_MEMBERS = 8
MAX_TITLE = 80


def members(conversation: Conversation) -> "QuerySet[User]":
    """A team chat's joined members."""
    return User.objects.filter(
        chat_participations__conversation=conversation, chat_participations__left_at__isnull=True
    ).order_by("first_name", "last_name", "pk")


def _join(conversation: Conversation, user: User, *, admin: bool = False, now: datetime | None = None) -> None:
    participant, created = Participant.objects.get_or_create(
        conversation=conversation, user=user, defaults={"side": Side.TEAM, "is_admin": admin}
    )
    if not created and (participant.left_at is not None or (admin and not participant.is_admin)):
        participant.left_at = None
        participant.is_admin = participant.is_admin or admin
        participant.joined_at = now or timezone.now()
        participant.save(update_fields=["left_at", "is_admin", "joined_at"])


def _leave(conversation: Conversation, user_ids: "Iterable[int]", now: datetime | None = None) -> None:
    Participant.objects.filter(conversation=conversation, user_id__in=list(user_ids), left_at__isnull=True).update(
        left_at=now or timezone.now()
    )


def _team_or_error(dojo: Dojo, users: "Iterable[User]") -> list[User]:
    allowed = set(access.team_accounts(dojo).values_list("pk", flat=True))
    users = list(users)
    if any(user.pk not in allowed for user in users):
        raise ConversationError(_("Only champions and mentors of this dojo can be in its team chats."))
    return users


def team_channel(dojo: Dojo) -> Conversation:
    """The dojo's `#team`: the whole team, kept in step (`sync_members`)."""
    conversation, created = Conversation.objects.get_or_create(
        dojo=dojo,
        kind=Conversation.TEAM_CHANNEL,
        follows=Conversation.DOJO_TEAM,
        defaults={"title": TEAM_CHANNEL_TITLE},
    )
    if created:
        sync_members(conversation)
    return conversation


def session_channel(event: Event) -> Conversation:
    """A session's team channel: its team (`Event.team`, champions and
    mentors), kept in step."""
    conversation, created = Conversation.objects.get_or_create(
        dojo=event.dojo,
        kind=Conversation.TEAM_CHANNEL,
        follows=Conversation.SESSION_TEAM,
        event=event,
        defaults={"title": event.name[:MAX_TITLE]},
    )
    if created:
        sync_members(conversation)
    return conversation


def create_channel(
    dojo: Dojo, creator: User, title: str, members_: "Iterable[User]", description: str = ""
) -> Conversation:
    """A channel the team makes, with the members it picks; its maker is its
    admin."""
    if not access.is_team_member(creator, dojo):
        raise ConversationError(_("Only the dojo's champion and mentors can make a team channel."))
    title = " ".join((title or "").split()).lstrip("#")[:MAX_TITLE]
    if not title:
        raise ConversationError(_("Give the channel a name."))
    picked = _team_or_error(dojo, members_)
    with transaction.atomic():
        conversation = Conversation.objects.create(
            dojo=dojo,
            kind=Conversation.TEAM_CHANNEL,
            follows=Conversation.MANUAL,
            title=title,
            description=(description or "").strip()[:500],
            created_by=creator,
        )
        _join(conversation, creator, admin=True)
        for user in picked:
            if user.pk != creator.pk:
                _join(conversation, user)
    return conversation


def start_direct(dojo: Dojo, creator: User, others: "Iterable[User]") -> Conversation:
    """A direct message between `creator` and one to seven other team
    members. The same people again open the chat they already have."""
    if not access.is_team_member(creator, dojo):
        raise ConversationError(_("Only the dojo's champion and mentors can send direct messages."))
    others = [user for user in _team_or_error(dojo, others) if user.pk != creator.pk]
    if not others:
        raise ConversationError(_("Pick who to write to."))
    if len(others) + 1 > MAX_DIRECT_MEMBERS:
        raise ConversationError(
            _("A direct message is for at most %(count)s people; for more, make a channel.")
            % {"count": MAX_DIRECT_MEMBERS}
        )
    wanted = {creator.pk, *(user.pk for user in others)}
    for existing in Conversation.objects.filter(dojo=dojo, kind=Conversation.DIRECT):
        if set(members(existing).values_list("pk", flat=True)) == wanted:
            return existing
    with transaction.atomic():
        conversation = Conversation.objects.create(dojo=dojo, kind=Conversation.DIRECT, created_by=creator)
        for user in [creator, *others]:
            _join(conversation, user)
    return conversation


def _require_admin(conversation: Conversation, user: User) -> None:
    if conversation.kind != Conversation.TEAM_CHANNEL or conversation.follows != Conversation.MANUAL:
        raise ConversationError(_("The members of this channel follow the team; nobody picks them."))
    is_admin = conversation.participants.filter(user=user, left_at__isnull=True, is_admin=True).exists()
    is_champion = conversation.dojo.memberships.managers().filter(user=user, role="champion").exists()
    if not (is_admin or is_champion):
        raise ConversationError(_("Only the channel's admins can change it."))


def add_members(conversation: Conversation, by: User, users: "Iterable[User]") -> None:
    _require_admin(conversation, by)
    for user in _team_or_error(conversation.dojo, users):
        _join(conversation, user)
    _after_membership(conversation)


def remove_member(conversation: Conversation, by: User, user: User) -> None:
    _require_admin(conversation, by)
    _leave(conversation, [user.pk])
    _after_membership(conversation)


def rename(conversation: Conversation, by: User, title: str, description: str = "") -> None:
    _require_admin(conversation, by)
    title = " ".join((title or "").split()).lstrip("#")[:MAX_TITLE]
    if not title:
        raise ConversationError(_("Give the channel a name."))
    conversation.title = title
    conversation.description = (description or "").strip()[:500]
    conversation.save(update_fields=["title", "description"])


def can_leave(conversation: Conversation, side: str = Side.TEAM) -> bool:
    """A picked channel, or a direct message between more than two; a family
    leaves Announcements or any group."""
    if conversation.is_group:
        return side == Side.FAMILY
    if conversation.kind == Conversation.TEAM_CHANNEL:
        return conversation.follows == Conversation.MANUAL
    return conversation.kind == Conversation.DIRECT and members(conversation).count() > 2


def leave(conversation: Conversation, user: User, side: str = Side.TEAM) -> None:
    if not can_leave(conversation, side):
        raise ConversationError(_("You can't leave this chat: it follows the team, or it's between two people."))
    if conversation.is_group:
        # By their own choice: keeping a group in step never adds them back;
        # a dojo's Announcements come back only with a new sign-up there
        # (`_take_in`, `access.signed_up_since`).
        Participant.objects.filter(conversation=conversation, user=user).update(left_at=timezone.now(), opted_out=True)
    else:
        _leave(conversation, [user.pk])
    _after_membership(conversation)


def sync_members(conversation: Conversation, now: datetime | None = None) -> None:
    """Keep a team chat's members in step: `#team` with the whole team, a
    session's channel with its team; in every team chat, someone no longer
    on the dojo's team leaves it (their messages stay)."""
    if conversation.is_group:
        _sync_families(conversation, now)
        return
    if not conversation.is_team_chat:
        return
    team = set(access.team_accounts(conversation.dojo).values_list("pk", flat=True))
    joined = set(members(conversation).values_list("pk", flat=True))
    if conversation.follows == Conversation.DOJO_TEAM:
        wanted = team
    elif conversation.follows == Conversation.SESSION_TEAM and conversation.event is not None:
        wanted = team & set(conversation.event.team.values_list("user_id", flat=True))
    else:
        wanted = joined & team
    for user in User.objects.filter(pk__in=wanted - joined):
        _join(conversation, user, now=now)
    _leave(conversation, joined - wanted, now=now)
    if wanted != joined:
        _after_membership(conversation)


def _sync_families(conversation: Conversation, now: datetime | None = None) -> None:
    """Announcements take in the dojo's current families
    (`access.announcement_families`: home dojo, or signed up for a session
    that hasn't ended) and keep them; a family leaves only by removing the
    chat (and comes back with a new sign-up after that), or when no child of
    its has anything to do with the dojo any more. A session's group follows
    its bookings; a picked group keeps its families while they're families of
    the dojo. A family that left a group by itself (`opted_out`) is never
    added back."""
    now = now or timezone.now()
    if conversation.follows == Conversation.DOJO_FAMILIES:
        _sync_announcements(conversation, now)
        return
    if conversation.follows == Conversation.SESSION_FAMILIES and conversation.event is not None:
        wanted = set(
            access.session_families(conversation.event, conversation.include_waiting).values_list("pk", flat=True)
        )
    else:
        wanted = set(group_families(conversation).values_list("pk", flat=True)) & set(
            access.dojo_families(conversation.dojo).values_list("pk", flat=True)
        )
    rows = {p.user_id: p for p in conversation.participants.filter(side=Side.FAMILY)}
    changed = False
    for user_id in wanted:
        row = rows.get(user_id)
        if row is None:
            Participant.objects.create(conversation=conversation, user_id=user_id, side=Side.FAMILY, joined_at=now)
            changed = True
        elif row.left_at is not None and not row.opted_out:
            row.left_at = None
            row.joined_at = now
            row.save(update_fields=["left_at", "joined_at"])
            changed = True
    gone = [uid for uid, row in rows.items() if uid not in wanted and row.left_at is None]
    if gone:
        Participant.objects.filter(conversation=conversation, user_id__in=gone).update(left_at=now)
        changed = True
    if changed:
        _after_membership(conversation)


def group_families(conversation: Conversation) -> "QuerySet[User]":
    """The families in Announcements or a group right now."""
    return User.objects.filter(
        chat_participations__conversation=conversation,
        chat_participations__side=Side.FAMILY,
        chat_participations__left_at__isnull=True,
    ).order_by("first_name", "last_name", "pk")


def announcements(dojo: Dojo) -> Conversation:
    """The dojo's Announcements, made the first time it's needed."""
    conversation, created = Conversation.objects.get_or_create(
        dojo=dojo, kind=Conversation.ANNOUNCEMENTS, follows=Conversation.DOJO_FAMILIES
    )
    if created:
        sync_members(conversation)
    return conversation


def _take_in(conversation: Conversation, family: User, row: Participant | None, now: datetime) -> bool:
    """Put `family` in a dojo's Announcements, unless it removed them and
    no child of its was signed up there since. Whether anything changed."""
    if row is None:
        Participant.objects.create(conversation=conversation, user=family, side=Side.FAMILY, joined_at=now)
        return True
    if row.left_at is None:
        return False
    if row.opted_out and not access.signed_up_since(family, conversation.dojo, row.left_at, now):
        return False
    row.left_at, row.joined_at, row.opted_out = None, now, False
    row.save(update_fields=["left_at", "joined_at", "opted_out"])
    return True


def _sync_announcements(conversation: Conversation, now: datetime) -> None:
    """A dojo's Announcements: take in its current families, and let go only
    of the families with no child linked to the dojo any more (a guardian
    removed from the child, say), never because a session ended."""
    rows = {p.user_id: p for p in conversation.participants.filter(side=Side.FAMILY).select_related("user")}
    changed = False
    for family in access.announcement_families(conversation.dojo, now):
        changed |= _take_in(conversation, family, rows.get(family.pk), now)
    current = [uid for uid, row in rows.items() if row.left_at is None]
    if current:
        linked = set(access.families_of(access.linked_children(conversation.dojo)).values_list("pk", flat=True))
        gone = [uid for uid in current if uid not in linked]
        if gone:
            Participant.objects.filter(conversation=conversation, user_id__in=gone).update(left_at=now)
            changed = True
    if changed:
        _after_membership(conversation)


def join_family_announcements(family: User, now: datetime | None = None) -> None:
    """Keep a family's Announcements in step when it opens its chats: into
    those of its children's home dojos and of the dojos where a child is
    signed up for a session that hasn't ended (`access.announcement_dojo_ids`).
    They stay after the session; the family removes one itself, and a new
    sign-up there after that brings it back. Out only of the dojos no child
    of its has anything to do with any more. Posting syncs the whole list
    too (`sync_members`)."""
    now = now or timezone.now()
    for dojo in Dojo.objects.public().filter(pk__in=access.announcement_dojo_ids(family, now)):
        conversation = announcements(dojo)
        _take_in(conversation, family, conversation.participants.filter(user=family).first(), now)
    Participant.objects.filter(
        user=family,
        side=Side.FAMILY,
        left_at__isnull=True,
        conversation__kind=Conversation.ANNOUNCEMENTS,
        conversation__follows=Conversation.DOJO_FAMILIES,
    ).exclude(conversation__dojo_id__in=access.linked_dojo_ids(family)).update(left_at=now)


def session_families_group(event: Event, include_waiting: bool = False) -> Conversation:
    """A session's families (and, with `include_waiting`, its waiting list),
    kept in step with its bookings."""
    conversation, created = Conversation.objects.get_or_create(
        dojo=event.dojo,
        kind=Conversation.ANNOUNCEMENT_GROUP,
        follows=Conversation.SESSION_FAMILIES,
        event=event,
        include_waiting=include_waiting,
        defaults={"title": event.name[:MAX_TITLE]},
    )
    if created:
        sync_members(conversation)
    return conversation


MAX_GROUP_FAMILIES = 60


def _families_of_children(dojo: Dojo, children: "Iterable[Ninja]") -> list[User]:
    reachable = set(access.reachable_children(dojo).values_list("pk", flat=True))
    picked = [child.pk for child in children]
    if any(pk not in reachable for pk in picked):
        raise ConversationError(_("Pick children of your own dojo."))
    return list(access.families_of(Ninja.objects.filter(pk__in=picked)))


def create_group(dojo: Dojo, creator: User, title: str, children: "Iterable[Ninja]") -> Conversation:
    """An announcement group of the families of the children the team
    picked: at most MAX_GROUP_FAMILIES families."""
    if not access.is_team(creator, dojo):
        raise ConversationError(_("You can't write to families for this dojo."))
    title = " ".join((title or "").split())[:MAX_TITLE]
    if not title:
        raise ConversationError(_("Give the group a name."))
    families = _families_of_children(dojo, children)
    if not families:
        raise ConversationError(_("Pick at least one child with a parent or guardian to write to."))
    if len(families) > MAX_GROUP_FAMILIES:
        raise ConversationError(
            _("A group has at most %(count)s families; for more, use Announcements or the Mail page.")
            % {"count": MAX_GROUP_FAMILIES}
        )
    with transaction.atomic():
        conversation = Conversation.objects.create(
            dojo=dojo,
            kind=Conversation.ANNOUNCEMENT_GROUP,
            follows=Conversation.MANUAL,
            title=title,
            created_by=creator,
        )
        Participant.objects.bulk_create(
            [Participant(conversation=conversation, user=family, side=Side.FAMILY) for family in families]
        )
    return conversation


def add_children(conversation: Conversation, by: User, children: "Iterable[Ninja]") -> None:
    if conversation.kind != Conversation.ANNOUNCEMENT_GROUP or conversation.follows != Conversation.MANUAL:
        raise ConversationError(_("The families of this group follow the session; nobody picks them."))
    if not access.is_team(by, conversation.dojo):
        raise ConversationError(_("You can't write to families for this dojo."))
    families = _families_of_children(conversation.dojo, children)
    rows = {p.user_id: p for p in conversation.participants.filter(side=Side.FAMILY)}
    current = {uid for uid, row in rows.items() if row.left_at is None}
    new = [f for f in families if f.pk not in current and not (f.pk in rows and rows[f.pk].opted_out)]
    if len(current) + len(new) > MAX_GROUP_FAMILIES:
        raise ConversationError(
            _("A group has at most %(count)s families; for more, use Announcements or the Mail page.")
            % {"count": MAX_GROUP_FAMILIES}
        )
    for family in new:
        Participant.objects.update_or_create(
            conversation=conversation, user=family, defaults={"side": Side.FAMILY, "left_at": None}
        )
    _after_membership(conversation)


def remove_family(conversation: Conversation, by: User, family: User) -> None:
    if conversation.kind != Conversation.ANNOUNCEMENT_GROUP or conversation.follows != Conversation.MANUAL:
        raise ConversationError(_("The families of this group follow the session; nobody picks them."))
    if not access.is_team(by, conversation.dojo):
        raise ConversationError(_("You can't write to families for this dojo."))
    _leave(conversation, [family.pk])
    _after_membership(conversation)


def sync_dojo(dojo_id: int) -> None:
    """Every team chat of a dojo, after its team changed."""
    for conversation in Conversation.objects.filter(dojo_id=dojo_id, kind__in=Conversation.TEAM_KINDS).select_related(
        "dojo", "event"
    ):
        sync_members(conversation)


def _after_membership(conversation: Conversation) -> None:
    readers = list(conversation.participants.values_list("user_id", flat=True))
    transaction.on_commit(lambda: clear_unread(*readers))


# --- saved messages and reminders (team chats) ------------------------------------------------

REMINDER_CHOICES = ("hour", "tomorrow", "week")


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


# --- polls (team chats) -----------------------------------------------------------------

MAX_POLL_OPTIONS = 10


def create_poll(
    conversation: Conversation,
    author: User,
    question: str,
    options: "Iterable[str]",
    *,
    multiple: bool = False,
    anonymous: bool = False,
    closes_at: datetime | None = None,
) -> Message:
    """A poll in a team chat: a message whose text is the question, with two
    to `MAX_POLL_OPTIONS` answers."""
    if not conversation.is_team_chat:
        raise ConversationError(_("Polls are for team chats."))
    cleaned = list(dict.fromkeys(" ".join(o.split())[:120] for o in options if o and o.strip()))
    if not 2 <= len(cleaned) <= MAX_POLL_OPTIONS:
        raise ConversationError(
            _("A poll needs between 2 and %(count)s different answers.") % {"count": MAX_POLL_OPTIONS}
        )
    with transaction.atomic():
        message = write(conversation, author, question, side=Side.TEAM)
        poll = Poll.objects.create(message=message, multiple=multiple, anonymous=anonymous, closes_at=closes_at)
        PollOption.objects.bulk_create(
            [PollOption(poll=poll, text=text, position=position) for position, text in enumerate(cleaned)]
        )
    return message


def create_availability_poll(conversation: Conversation, author: User, event: Event) -> Message:
    """Who's available for a session: Yes / Maybe / No, one answer each, not
    anonymous, so its yes answers can go on the session's team."""
    if not conversation.is_team_chat:
        raise ConversationError(_("Polls are for team chats."))
    if event.dojo_id != conversation.dojo_id or event.start_time < timezone.now():
        raise ConversationError(_("Pick one of the dojo's coming sessions."))
    question = _("Who's available for %(session)s on %(date)s?") % {
        "session": event.name,
        "date": date_format(timezone.localtime(event.start_time), "l j F H:i"),
    }
    with transaction.atomic():
        message = write(conversation, author, question, side=Side.TEAM, about_event=event)
        poll = Poll.objects.create(message=message, event=event)
        PollOption.objects.bulk_create(
            [
                PollOption(poll=poll, text=str(label), position=position, availability=key)
                for position, (key, label) in enumerate(PollOption.AVAILABILITY_CHOICES)
            ]
        )
    return message


def vote(poll: Poll, user: User, option_ids: "Iterable[int]", now: datetime | None = None) -> None:
    """`user`'s answer: one option, or for a poll with several answers the
    set they ticked (none takes their answer back)."""
    if poll.is_closed(now):
        raise ConversationError(_("This poll is closed."))
    if poll.message.is_deleted:
        raise ConversationError(_("This message was deleted."))
    chosen = list(poll.options.filter(pk__in=list(option_ids)))
    if not poll.multiple and len(chosen) > 1:
        raise ConversationError(_("Pick one answer."))
    with transaction.atomic():
        PollVote.objects.filter(option__poll=poll, user=user).delete()
        PollVote.objects.bulk_create([PollVote(option=option, user=user) for option in chosen])
    _on_commit_update(poll.message)


def add_yes_to_team(poll: Poll, user: User) -> int:
    """Put an availability poll's yes answers on its session's team: their
    active memberships of the session's dojo, the same rule as the session's
    form, by someone who may manage the dojo's sessions. Returns how many
    were added."""
    from dojos.access import MANAGE_EVENTS, ROLE_CAPABILITIES, managing_membership

    event = poll.event
    if event is None:
        raise ConversationError(_("This poll isn't about a session."))
    membership = managing_membership(user, event.dojo)
    if membership is None or MANAGE_EVENTS not in ROLE_CAPABILITIES[membership.role]:
        raise ConversationError(_("Only someone who manages the dojo's sessions can change a session's team."))
    yes = PollVote.objects.filter(option__poll=poll, option__availability=PollOption.YES).values("user_id")
    memberships = list(event.dojo.memberships.active().filter(user_id__in=yes).exclude(pk__in=event.team.all()))
    if memberships:
        event.team.add(*memberships)
    return len(memberships)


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


# --- unread counts --------------------------------------------------------------


def _unread_key(user_id: int) -> str:
    return f"conversations:unread:{user_id}"


def clear_unread(*user_ids: int) -> None:
    cache.delete_many([_unread_key(user_id) for user_id in user_ids])


def unread_counts(user: User) -> dict[str, int]:
    """{"family": chats of the family with unread messages, "team": the
    team's chats with families that need an answer plus its unread team
    chats}, cached per account."""
    key = _unread_key(user.pk)
    cached: dict[str, int] | None = cache.get(key)
    if cached is not None:
        return cached
    from .queries import family_unread_count, team_space_unread_count, team_waiting_count

    counts = {
        "family": family_unread_count(user),
        "team": team_waiting_count(user) + team_space_unread_count(user),
    }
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
        event = {"type": "chat.change", "conversation": conversation_id, "message": message_id, "new": new}
        async_to_sync(_send_to_groups)(layer, [f"chat_user_{user_id}" for user_id in set(readers)], event)
    except Exception:  # noqa: BLE001 - live updates are a nicety, never a failure
        logger.warning("conversations: live update failed", exc_info=True)


async def _send_to_groups(layer: Any, groups: list[str], event: dict[str, Any]) -> None:
    """One trip into the event loop for every reader, the sends side by
    side: a dojo's Announcements has every family of the dojo as a reader,
    and one `async_to_sync` per reader cost about 7 ms each (CAPACITY.md)."""
    await asyncio.gather(*(layer.group_send(group, event) for group in groups))


# --- push on phones (phase 6, conversations.push) ------------------------------

MAX_DEVICES = 10


def device_label(user_agent: str) -> str:
    """ "Firefox on Android" from a browser's User-Agent, for the devices list."""
    agent = user_agent or ""
    browser = next(
        (
            name
            for marker, name in (
                ("Edg/", "Edge"),
                ("OPR/", "Opera"),
                ("SamsungBrowser", "Samsung Internet"),
                ("Firefox/", "Firefox"),
                ("FxiOS", "Firefox"),
                ("CriOS", "Chrome"),
                ("Chrome/", "Chrome"),
                ("Safari/", "Safari"),
            )
            if marker in agent
        ),
        "",
    )
    system = next(
        (
            name
            for marker, name in (
                ("Android", "Android"),
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Windows", "Windows"),
                ("Mac OS X", "macOS"),
                ("CrOS", "ChromeOS"),
                ("Linux", "Linux"),
            )
            if marker in agent
        ),
        "",
    )
    if browser and system:
        return _("%(browser)s on %(system)s") % {"browser": browser, "system": system}
    return browser or system or _("A browser")


def endpoint_hash(endpoint: str) -> str:
    import hashlib

    return hashlib.sha256(endpoint.encode()).hexdigest()


def _valid_key(value: str, length: int) -> bool:
    import base64
    import binascii

    try:
        return len(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))) == length
    except (binascii.Error, ValueError):
        return False


def add_device(user: User, endpoint: str, p256dh: str, auth: str, user_agent: str = "") -> PushSubscription:
    """This browser turned notifications on: remember its push address and
    keys (one row per address, so a browser that changes accounts moves
    with it). At most `MAX_DEVICES` per account: the oldest goes."""
    if not access.can_chat(user):
        raise ConversationError(_("Notifications are for the chat's users."))
    if not endpoint.startswith("https://") or len(endpoint) > 1000:
        raise ConversationError(_("This browser's push address isn't one we can use."))
    if not (_valid_key(p256dh, 65) and _valid_key(auth, 16)):
        raise ConversationError(_("This browser's push keys aren't ones we can use."))
    with transaction.atomic():
        subscription, _created = PushSubscription.objects.update_or_create(
            endpoint_hash=endpoint_hash(endpoint),
            defaults={
                "endpoint": endpoint,
                "user": user,
                "p256dh": p256dh,
                "auth": auth,
                "device_label": device_label(user_agent)[:100],
                "failures": 0,
            },
        )
        stale = list(user.push_subscriptions.order_by("-created_at", "-pk").values_list("pk", flat=True)[MAX_DEVICES:])
        PushSubscription.objects.filter(pk__in=stale).delete()
    return subscription


def remove_device(user: User, *, pk: int | None = None, endpoint: str = "") -> int:
    """Forget one of `user`'s devices (by id, or by the browser's push
    address when it turns notifications off itself); how many went."""
    devices = user.push_subscriptions.all()
    if pk is not None:
        devices = devices.filter(pk=pk)
    elif endpoint:
        devices = devices.filter(endpoint_hash=endpoint_hash(endpoint))
    else:
        return 0
    removed, _rows = devices.delete()
    return removed
