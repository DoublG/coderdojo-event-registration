"""Writing a message: every rule it meets (`_checked_body`), who gets told (`_deliver`), files, scheduled messages, mentions and the bell."""

import os
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts.models import Ninja, User
from dojos.models import Dojo
from events.models import Event

from .. import access, push
from ..models import Attachment, Conversation, Delivery, Mention, Message, Participant, Side

if TYPE_CHECKING:
    from django.core.files import File
    from django.core.files.uploadedfile import UploadedFile
    from django.db.models import QuerySet

    from mailing.models import EmailMessage

from .base import FIRST_CONTACT_DAYS, MAX_LENGTH, ConversationError, logger
from .live import _after_change, _readers
from .team import group_families, members, sync_members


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
