"""Polls and "who's available?" in team chats."""

from datetime import datetime
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from accounts.models import User
from events.models import Event

from ..models import Conversation, Message, Poll, PollOption, PollVote, Side
from .base import ConversationError
from .live import _on_commit_update
from .writing import write

if TYPE_CHECKING:
    from collections.abc import Iterable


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
