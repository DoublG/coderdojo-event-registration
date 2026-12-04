"""What the chat app shows of each message (`Bubble`): fetched for a whole page at once (`_BubbleLookups`), with reactions, ticks, files, polls, link cards and, for the team, how each family was told."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from mailing.models import EmailMessage

from ..models import (
    Attachment,
    Conversation,
    Delivery,
    Mention,
    Message,
    Poll,
    PollOption,
    PollVote,
    Reaction,
    SavedMessage,
    Side,
)
from .lists import _epoch


@dataclass
class PollOptionView:
    option: "PollOption"
    count: int
    percent: int
    mine: bool
    voters: list[str]


@dataclass
class PollView:
    poll: "Poll"
    options: list[PollOptionView]
    voters: int  # people who answered
    closed: bool
    voted: bool  # the viewer answered
    yes_not_on_team: int = 0  # availability poll: yes answers not on the session's team yet


@dataclass
class Bubble:
    message: Message
    mine: bool  # on the viewer's side (the right)
    own: bool = False  # written by the viewer themselves ("You")
    read_count: int = 0  # team channels: how many other members read it
    reader_total: int = 0
    reply_count: int = 0  # team chats: replies in its thread
    last_reply_at: datetime | None = None
    mention_names: list[str] = field(default_factory=list)
    team_chat: bool = False
    poll: PollView | None = None
    is_mail = False
    saved: bool = False
    remind_at: datetime | None = None
    group: dict[str, int] = field(default_factory=dict)  # team's view of a group message: told, read, ...
    answers_count: int = 0  # families' private answers to a group message
    attachments: list["Attachment"] = field(default_factory=list)
    previews: list[dict[str, Any]] = field(default_factory=list)  # the site's own pages it links to
    reactions: list[tuple[str, int, bool]] = field(default_factory=list)  # (emoji, count, mine)
    reacted_by: dict[str, list[str]] = field(default_factory=dict)  # team only: emoji -> names
    tick: str = ""  # "sent", "delivered" or "read", on the viewer's own side
    delivery: str = ""  # the team's line under its message: what reached the family
    delivery_at: datetime | None = None
    can_edit: bool = False
    can_delete: bool = False
    answered_subject: str = ""  # a reply by email: the subject of the mail it answers

    @property
    def when(self) -> datetime:
        return self.message.created_at

    @property
    def choices(self) -> list[str]:
        """The six reactions, for the picker."""
        return Reaction.EMOJI


def _answered_subjects(messages: list[Message]) -> dict[int, str]:
    """The subjects of the mails replies by email answer (cleared with the
    mail's content after a year)."""
    ids = {m.in_reply_to_mail_id for m in messages if m.in_reply_to_mail_id and not m.is_deleted}
    if not ids:
        return {}
    return dict(EmailMessage.objects.select_related(None).filter(pk__in=ids).values_list("pk", "subject"))


def bubbles(conversation: Conversation, messages: list[Message], viewer: User, side: str) -> list[Bubble]:
    """The messages as the viewer's page shows them: what's gathered once for
    all of them (`_BubbleLookups`), then each bubble from it."""
    lookups = _BubbleLookups.gather(conversation, messages, viewer, side)
    return [lookups.bubble(message) for message in messages]


@dataclass
class _BubbleLookups:
    """Everything a page of bubbles needs from the database, one query per
    kind for all the messages together."""

    conversation: Conversation
    viewer: User
    side: str
    now: datetime
    reactions: dict[int, list[Reaction]]
    reads: list[datetime]
    deliveries: dict[int, Delivery]
    team_reads: dict[int, datetime]
    replies: dict[int, tuple[int, datetime | None]]
    polls: dict[int, PollView]
    attachments: dict[int, list[Attachment]]
    previews: dict[int, list[dict[str, Any]]]
    answered: dict[int, str]
    groups: dict[int, tuple[dict[str, int], int]]
    saved: dict[int, datetime | None]
    mention_names: dict[int, list[str]]

    @classmethod
    def gather(cls, conversation: Conversation, messages: list[Message], viewer: User, side: str) -> "_BubbleLookups":
        ids = [m.pk for m in messages]
        team_chat = conversation.is_team_chat
        reactions: dict[int, list[Reaction]] = defaultdict(list)
        for reaction in Reaction.objects.filter(message_id__in=ids).select_related("user"):
            reactions[reaction.message_id].append(reaction)
        family_side_view = side == Side.TEAM and not team_chat
        return cls(
            conversation=conversation,
            viewer=viewer,
            side=side,
            now=timezone.now(),
            reactions=reactions,
            reads=_other_side_reads(conversation, side),
            deliveries=_family_deliveries(conversation, ids) if family_side_view else {},
            team_reads=_member_reads(conversation) if team_chat else {},
            replies=_reply_counts(ids) if team_chat else {},
            polls=_polls(ids, viewer) if team_chat else {},
            attachments=_attachments(ids) if team_chat else {},
            previews=link_previews([m for m in messages if not m.is_deleted]),
            answered=_answered_subjects(messages),
            groups=_group_summaries(conversation, ids) if conversation.is_group and side == Side.TEAM else {},
            saved=_saved(viewer, ids) if team_chat else {},
            mention_names=_mention_names(ids) if team_chat else {},
        )

    def bubble(self, message: Message) -> Bubble:
        conversation = self.conversation
        own = message.author_id == self.viewer.pk
        # In a team chat everyone is on the team's side: "mine" is what I wrote.
        mine = own if conversation.is_team_chat else message.side == self.side
        bubble = Bubble(message=message, mine=mine, own=own, team_chat=conversation.is_team_chat)
        self._reactions(bubble, message)
        if mine and not message.is_deleted:
            self._tick(bubble, message)
        bubble.reply_count, bubble.last_reply_at = self.replies.get(message.pk, (0, None))
        bubble.mention_names = self.mention_names.get(message.pk, [])
        bubble.poll = self.polls.get(message.pk)
        bubble.attachments = self.attachments.get(message.pk, [])
        if message.pk in self.groups:
            bubble.group, bubble.answers_count = self.groups[message.pk]
        bubble.previews = self.previews.get(message.pk, [])
        bubble.answered_subject = self.answered.get(message.in_reply_to_mail_id or 0, "")
        bubble.saved = message.pk in self.saved
        bubble.remind_at = self.saved.get(message.pk)
        bubble.can_edit, bubble.can_delete = self._permissions(message, own)
        return bubble

    def _reactions(self, bubble: Bubble, message: Message) -> None:
        counts: dict[str, list[Reaction]] = defaultdict(list)
        for reaction in self.reactions[message.pk]:
            counts[reaction.emoji].append(reaction)
        bubble.reactions = [
            (emoji, len(items), any(r.user_id == self.viewer.pk for r in items))
            for emoji in Reaction.EMOJI
            if (items := counts.get(emoji))
        ]
        if self.side == Side.TEAM:
            bubble.reacted_by = {
                emoji: [r.user.get_full_name() or r.user.get_username() for r in items]
                for emoji, items in counts.items()
            }

    def _tick(self, bubble: Bubble, message: Message) -> None:
        """Sent, delivered or read, on the viewer's own messages; and the
        team's line under its message about what reached the family."""
        delivery = self.deliveries.get(message.pk)
        if self.conversation.is_team_chat:
            others = [at for user_id, at in self.team_reads.items() if user_id != message.author_id]
            bubble.read_count = sum(1 for at in others if at >= message.created_at)
            bubble.reader_total = len(self.team_reads) - (1 if message.author_id in self.team_reads else 0)
            read = bubble.read_count > 0
        else:
            read = any(at >= message.created_at for at in self.reads)
        if read:
            bubble.tick = "read"
        elif delivery is not None and _reached(delivery):
            bubble.tick = "delivered"
        else:
            bubble.tick = "sent"
        if self.side == Side.TEAM and delivery is not None:
            bubble.delivery, bubble.delivery_at = _delivery_line(delivery)

    def _permissions(self, message: Message, own: bool) -> tuple[bool, bool]:
        """(can edit, can delete): the author within its time, and the team
        removing a family's message in their chat."""
        from ..services import DELETE_HOURS, EDIT_MINUTES

        if message.is_deleted:
            return False, False
        age = (self.now - message.created_at).total_seconds()
        moderates = self.side == Side.TEAM and not self.conversation.is_team_chat
        return own and age < EDIT_MINUTES * 60, (own and age < DELETE_HOURS * 3600) or moderates


def _reached(delivery: Delivery) -> bool:
    """Mailed or pushed, and it arrived."""
    return (delivery.outcome == Delivery.MAILED or bool(delivery.pushed_at)) and _arrived(delivery)


def _attachments(ids: list[int]) -> dict[int, list[Attachment]]:
    found: dict[int, list[Attachment]] = defaultdict(list)
    for attachment in Attachment.objects.filter(message_id__in=ids).order_by("pk"):
        found[attachment.message_id].append(attachment)
    return found


def _saved(viewer: User, ids: list[int]) -> dict[int, datetime | None]:
    return dict(SavedMessage.objects.filter(user=viewer, message_id__in=ids).values_list("message_id", "remind_at"))


def _mention_names(ids: list[int]) -> dict[int, list[str]]:
    from ..services import mention_handles

    names: dict[int, list[str]] = defaultdict(list)
    for mention in Mention.objects.filter(message_id__in=ids).select_related("user"):
        names[mention.message_id].extend(mention_handles(mention.user))
    return names


def _polls(ids: list[int], viewer: User) -> dict[int, PollView]:
    """The polls among `ids`, with their counts and who answered."""
    polls = list(Poll.objects.filter(message_id__in=ids).select_related("event").prefetch_related("options"))
    if not polls:
        return {}
    votes: dict[int, list[PollVote]] = defaultdict(list)
    for vote in PollVote.objects.filter(option__poll__in=polls).select_related("user"):
        votes[vote.option_id].append(vote)
    on_team: dict[int, set[int]] = {}
    for poll in polls:
        if poll.event is not None:
            on_team[poll.pk] = set(poll.event.team.values_list("user_id", flat=True))
    result = {}
    for poll in polls:
        options = list(poll.options.all())
        voters = {vote.user_id for option in options for vote in votes[option.pk]}
        views = []
        for option in options:
            option_votes = votes[option.pk]
            views.append(
                PollOptionView(
                    option=option,
                    count=len(option_votes),
                    percent=round(100 * len(option_votes) / len(voters)) if voters else 0,
                    mine=any(vote.user_id == viewer.pk for vote in option_votes),
                    voters=[] if poll.anonymous else [vote.user.team_name for vote in option_votes],
                )
            )
        yes_users = {
            vote.user_id for option in options if option.availability == PollOption.YES for vote in votes[option.pk]
        }
        result[poll.message_id] = PollView(
            poll=poll,
            options=views,
            voters=len(voters),
            closed=poll.is_closed(),
            voted=viewer.pk in voters,
            yes_not_on_team=len(yes_users - on_team.get(poll.pk, set())) if poll.event is not None else 0,
        )
    return result


def link_previews(messages: list[Message]) -> dict[int, list[dict[str, Any]]]:
    """A card for each of the site's own public pages a message links to: a
    session (its date) or a dojo. Two queries for the whole page."""
    from dojos.models import Dojo
    from events.models import Event

    wanted = {m.pk: pages for m in messages if (pages := _linked_pages(m.body))}
    if not wanted:
        return {}
    event_ids = {pk for items in wanted.values() for kind, pk in items if kind == "event"}
    dojo_ids = {pk for items in wanted.values() for kind, pk in items if kind == "dojo"}
    found = {
        "event": {e.pk: e for e in Event.objects.visible().filter(pk__in=event_ids)} if event_ids else {},
        "dojo": {d.pk: d for d in Dojo.objects.public().filter(pk__in=dojo_ids)} if dojo_ids else {},
    }
    result: dict[int, list[dict[str, Any]]] = {}
    for message_id, items in wanted.items():
        cards = [_card(kind, found[kind][pk]) for kind, pk in dict.fromkeys(items) if pk in found[kind]]
        if cards:
            result[message_id] = cards
    return result


def _linked_pages(body: str) -> list[tuple[str, int]]:
    """("event" or "dojo", id) for each of the site's own session and dojo
    pages `body` links to."""
    from django.urls import Resolver404, resolve

    from ..templatetags.chat import URL_RE, is_own_url

    pages = []
    for url in URL_RE.findall(body):
        url = url.rstrip(".,;:!?)]}'\"")
        if not is_own_url(url):
            continue
        try:
            match = resolve(urlsplit(url).path)
        except Resolver404:
            continue
        if match.url_name == "event_detail":
            pages.append(("event", int(match.kwargs["event_id"])))
        elif match.url_name == "dojo_detail":
            pages.append(("dojo", int(match.kwargs["dojo_id"])))
    return pages


def _card(kind: str, page: Any) -> dict[str, Any]:
    if kind == "event":
        return {
            "kind": kind,
            "title": page.name,
            "when": page.start_time,
            "place": page.dojo.name,
            "url": reverse("event_detail", args=[page.pk]),
        }
    return {"kind": kind, "title": page.name, "when": None, "place": "", "url": reverse("dojo_detail", args=[page.pk])}


def _group_summaries(conversation: Conversation, ids: list[int]) -> dict[int, tuple[dict[str, int], int]]:
    """For the team: how many families each group message reached, how, and
    how many read it or answered privately."""
    from django.db.models import Count

    reads = [
        read_at
        for read_at in conversation.participants.filter(side=Side.FAMILY).values_list("last_read_at", flat=True)
        if read_at is not None
    ]
    summary: dict[int, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "told": 0, "not_notified": 0, "undeliverable": 0}
    )
    for delivery in Delivery.objects.filter(message_id__in=ids).select_related("mail").only(*DELIVERY_LINE_FIELDS):
        line = summary[delivery.message_id]
        line["total"] += 1
        key, _when = _delivery_line(delivery)
        if key in ("mailed", "pushed"):
            line["told"] += 1
        elif key in ("not_notified", "undeliverable"):
            line[key] += 1
    answers = dict(
        Message.objects.filter(answers_id__in=ids)
        .values("answers_id")
        .annotate(n=Count("pk"))
        .values_list("answers_id", "n")
    )
    created = dict(Message.objects.filter(pk__in=ids).values_list("pk", "created_at"))
    result = {}
    for message_id in ids:
        line = dict(summary[message_id])
        line["read"] = sum(1 for read_at in reads if read_at >= created[message_id])
        result[message_id] = (line, answers.get(message_id, 0))
    return result


def _reply_counts(ids: list[int]) -> dict[int, tuple[int, datetime | None]]:
    from django.db.models import Count, Max

    rows = (
        Message.objects.filter(thread_root_id__in=ids, deleted_at__isnull=True, send_at__isnull=True)
        .values("thread_root_id")
        .annotate(count=Count("pk"), last=Max("created_at"))
    )
    return {row["thread_root_id"]: (row["count"], row["last"]) for row in rows}


def _member_reads(conversation: Conversation) -> dict[int, datetime]:
    """A team chat's joined members and when each last read it."""
    epoch = _epoch()
    return {
        user_id: read_at or epoch
        for user_id, read_at in conversation.participants.filter(left_at__isnull=True).values_list(
            "user_id", "last_read_at"
        )
    }


def _other_side_reads(conversation: Conversation, side: str) -> list[datetime]:
    """When the other side last read: the family's read for the team's view,
    every team member's for the family's view ("read by the dojo")."""
    other = Side.FAMILY if side == Side.TEAM else Side.TEAM
    return [
        read_at
        for read_at in conversation.participants.filter(side=other).values_list("last_read_at", flat=True)
        if read_at is not None
    ]


def _family_deliveries(conversation: Conversation, ids: list[int]) -> dict[int, Delivery]:
    """What reached the family (or a visitor chat's visitor) of each team message."""
    if conversation.kind == Conversation.VISITOR_CHAT:
        rows = Delivery.objects.filter(message_id__in=ids, user__isnull=True)
    elif conversation.family_id is None:
        return {}
    else:
        rows = Delivery.objects.filter(message_id__in=ids, user_id=conversation.family_id)
    return {d.message_id: d for d in rows.select_related("mail").only(*DELIVERY_LINE_FIELDS)}


def _arrived(delivery: Delivery) -> bool:
    return delivery.pushed_at is not None or (
        delivery.mail is not None and delivery.mail.status == EmailMessage.Status.SENT
    )


# What `_delivery_line` reads: never a mail's subject or body (an Announcements
# message has a delivery, often with a mail, per family of the dojo).
DELIVERY_LINE_FIELDS = ("message_id", "pushed_at", "outcome", "mail__status", "mail__sent_at", "mail__created_at")


def _delivery_line(delivery: Delivery) -> tuple[str, datetime | None]:
    """The team's line under its message (decision 15): a key the template
    turns into words, and its time."""
    if delivery.pushed_at is not None:
        return "pushed", delivery.pushed_at
    if delivery.outcome == Delivery.MAILED and delivery.mail is not None:
        status = delivery.mail.status
        if status in {EmailMessage.Status.BOUNCED, EmailMessage.Status.FAILED}:
            return "undeliverable", None
        if status == EmailMessage.Status.SUPPRESSED:
            return "not_notified", None
        return "mailed", delivery.mail.sent_at or delivery.mail.created_at
    if delivery.outcome == Delivery.SUMMARY:
        return "summary", None
    if delivery.outcome == Delivery.NOT_NOTIFIED:
        return "not_notified", None
    return "", None
