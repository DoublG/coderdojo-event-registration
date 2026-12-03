"""What the chat pages read (DATA_MODEL_MESSAGES.md §32): the chat list, a
chat's timeline with its reactions and ticks, and the unread counts. A fixed
number of queries per page, whatever the number of messages."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from django.db.models import DateTimeField, Exists, F, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy

from accounts.models import User
from mailing.models import EmailMessage

from . import access
from .models import (
    Attachment,
    Conversation,
    Delivery,
    Mention,
    Message,
    Participant,
    Poll,
    PollOption,
    PollVote,
    Reaction,
    SavedMessage,
    Side,
)

PAGE_SIZE = 50


def _epoch() -> datetime:
    return timezone.make_aware(datetime(2000, 1, 1))


def _read_at(user: User) -> Subquery:
    return Subquery(Participant.objects.filter(conversation=OuterRef("pk"), user=user).values("last_read_at")[:1])


def _unread_for(user: User) -> Exists:
    """A message by someone else after the aliased `read_at`."""
    return Exists(
        Message.objects.filter(
            conversation=OuterRef("pk"),
            deleted_at__isnull=True,
            send_at__isnull=True,
            created_at__gt=OuterRef("read_at"),
        ).exclude(author=user)
    )


def family_chats(user: User) -> QuerySet[Conversation]:
    """`user`'s own dojo chats, as the family."""
    return (
        Conversation.objects.filter(family=user, kind=Conversation.DOJO_CHAT)
        .select_related("dojo")
        .alias(read_at=Coalesce(_read_at(user), _epoch(), output_field=DateTimeField()))
        .annotate(unread=_unread_for(user))
    )


def team_chats(user: User, dojo_ids: list[int] | None = None) -> QuerySet[Conversation]:
    """The dojo chats `user` reads as a team member (not their own family's)
    and the visitor chats, with at least one message."""
    ids = access.team_dojo_ids(user) if dojo_ids is None else dojo_ids
    return (
        Conversation.objects.filter(
            dojo_id__in=ids,
            kind__in=[Conversation.DOJO_CHAT, Conversation.VISITOR_CHAT],
            last_message_at__isnull=False,
        )
        .exclude(family=user)
        .select_related("dojo", "family")
        .alias(read_at=Coalesce(_read_at(user), _epoch(), output_field=DateTimeField()))
        .annotate(unread=_unread_for(user))
    )


def team_space_chats(user: User, dojo_ids: list[int] | None = None) -> QuerySet[Conversation]:
    """The team chats (channels, direct messages) `user` is a joined member
    of, in the dojos whose team they're on."""
    ids = access.managed_dojo_ids(user) if dojo_ids is None else dojo_ids
    return (
        Conversation.objects.filter(
            dojo_id__in=ids,
            kind__in=Conversation.TEAM_KINDS,
            participants__user=user,
            participants__left_at__isnull=True,
        )
        .select_related("dojo", "event")
        .alias(read_at=Coalesce(_read_at(user), _epoch(), output_field=DateTimeField()))
        .annotate(unread=_unread_for(user))
    )


def family_groups(user: User) -> QuerySet[Conversation]:
    """Announcements and groups `user` is in as a family."""
    return (
        Conversation.objects.filter(
            kind__in=Conversation.GROUP_KINDS,
            participants__user=user,
            participants__side=Side.FAMILY,
            participants__left_at__isnull=True,
        )
        .select_related("dojo", "event")
        .alias(read_at=Coalesce(_read_at(user), _epoch(), output_field=DateTimeField()))
        .annotate(unread=_unread_for(user))
    )


def team_groups(user: User, dojo_ids: list[int] | None = None) -> QuerySet[Conversation]:
    """The Announcements and groups of the dojos `user` writes to families for."""
    ids = access.team_dojo_ids(user) if dojo_ids is None else dojo_ids
    return (
        Conversation.objects.filter(dojo_id__in=ids, kind__in=Conversation.GROUP_KINDS)
        .select_related("dojo", "event")
        .alias(read_at=Coalesce(_read_at(user), _epoch(), output_field=DateTimeField()))
        .annotate(unread=_unread_for(user))
    )


def family_unread_count(user: User) -> int:
    # A Q: the annotation is lost on the queryset's declared type, not in the query.
    return family_chats(user).filter(Q(unread=True)).count() + family_groups(user).filter(Q(unread=True)).count()


def team_waiting_count(user: User, dojo_id: int | None = None) -> int:
    """The team's chats with families that need an answer."""
    chats = team_chats(user, None if dojo_id is None else [d for d in access.team_dojo_ids(user) if d == dojo_id])
    return chats.filter(needs_answer=True).count()


@dataclass
class ListRow:
    conversation: Conversation
    side: str  # the viewer's side
    title: str
    preview: str
    preview_at: datetime | None
    unread: bool
    pinned: bool = False
    archived: bool = False


def team_space_unread_count(user: User) -> int:
    return team_space_chats(user).filter(Q(unread=True)).count()


def chat_list(user: User, dojo_id: int | None = None) -> dict[str, list[ListRow]]:
    """The chat list: {"family": the account's own dojo chats, "team": the
    dojo chats it reads as a team member, needing an answer first,
    "channels" and "direct": its team chats}."""
    family = list(family_chats(user).order_by(F("last_message_at").desc(nulls_last=True), "-pk"))
    team_ids = access.team_dojo_ids(user)
    space_ids = access.managed_dojo_ids(user)
    if dojo_id is not None:
        family = [c for c in family if c.dojo_id == dojo_id]
        team_ids = [d for d in team_ids if d == dojo_id]
        space_ids = [d for d in space_ids if d == dojo_id]
    team = list(team_chats(user, team_ids).order_by("-needs_answer", "-last_message_at", "-pk"))
    space = list(
        team_space_chats(user, space_ids).order_by(F("last_message_at").desc(nulls_last=True), "title", "-pk")
    )
    groups_as_family = list(family_groups(user).order_by("kind", F("last_message_at").desc(nulls_last=True)))
    groups_as_team = list(team_groups(user, team_ids).order_by("kind", F("last_message_at").desc(nulls_last=True)))
    if dojo_id is not None:
        groups_as_family = [c for c in groups_as_family if c.dojo_id == dojo_id]
    channels = [c for c in space if c.kind == Conversation.TEAM_CHANNEL]
    direct = [c for c in space if c.kind == Conversation.DIRECT]
    names = direct_names([c.pk for c in direct], user)
    last = _last_messages([c.pk for c in family + team + space + groups_as_family + groups_as_team])

    def row(conversation: Conversation, side: str) -> ListRow:
        message = last.get(conversation.pk)
        if conversation.kind == Conversation.ANNOUNCEMENTS:
            title = str(_("Announcements"))
        elif conversation.kind == Conversation.ANNOUNCEMENT_GROUP:
            title = conversation.title
        elif conversation.kind == Conversation.TEAM_CHANNEL:
            title = f"#{conversation.title}"
        elif conversation.kind == Conversation.DIRECT:
            title = names.get(conversation.pk, "")
        elif side == Side.FAMILY:
            title = conversation.dojo.name
        elif conversation.kind == Conversation.VISITOR_CHAT:
            title = conversation.visitor_name
        else:
            family_account = conversation.family
            title = family_account.get_full_name() if family_account else ""
        return ListRow(
            conversation=conversation,
            side=side,
            title=title,
            preview=_preview(message),
            preview_at=message.created_at if message else None,
            unread=bool(getattr(conversation, "unread", False)),
        )

    sections = {
        "family": [row(c, Side.FAMILY) for c in family],
        "team": [row(c, Side.TEAM) for c in team],
        "channels": [row(c, Side.TEAM) for c in channels],
        "direct": [row(c, Side.TEAM) for c in direct],
        "family_groups": [row(c, Side.FAMILY) for c in groups_as_family],
        "team_groups": [row(c, Side.TEAM) for c in groups_as_team],
    }
    # Someone's own pins and archive: pinned chats on top, archived ones in
    # their own section, out of the others.
    flags = {
        conversation_id: (pinned, archived)
        for conversation_id, pinned, archived in Participant.objects.filter(
            user=user, conversation_id__in=[c.pk for c in family + team + space + groups_as_family + groups_as_team]
        ).values_list("conversation_id", "pinned", "archived")
    }
    pinned_rows: list[ListRow] = []
    archived_rows: list[ListRow] = []
    for key, rows in sections.items():
        kept = []
        for item in rows:
            item.pinned, item.archived = flags.get(item.conversation.pk, (False, False))
            if item.pinned:
                pinned_rows.append(item)
            elif item.archived:
                archived_rows.append(item)
            else:
                kept.append(item)
        sections[key] = kept
    sections["pinned"] = pinned_rows
    sections["archived"] = archived_rows
    return sections


def direct_names(conversation_ids: list[int], viewer: User) -> dict[int, str]:
    """A direct message's name: the other members' names."""
    names: dict[int, list[str]] = defaultdict(list)
    rows = (
        Participant.objects.filter(conversation_id__in=conversation_ids, left_at__isnull=True)
        .exclude(user=viewer)
        .select_related("user")
        .order_by("user__first_name", "user__last_name")
    )
    for participant in rows:
        names[participant.conversation_id].append(participant.user.team_name)
    return {conversation_id: ", ".join(items) for conversation_id, items in names.items()}


def chat_title(conversation: Conversation, viewer: User, side: str) -> str:
    """The open chat's name for `viewer`."""
    if conversation.kind == Conversation.ANNOUNCEMENTS:
        return str(_("Announcements"))
    if conversation.kind == Conversation.ANNOUNCEMENT_GROUP:
        return conversation.title
    if conversation.kind == Conversation.TEAM_CHANNEL:
        return f"#{conversation.title}"
    if conversation.kind == Conversation.DIRECT:
        return direct_names([conversation.pk], viewer).get(conversation.pk, "")
    if side == Side.FAMILY:
        return conversation.dojo.name
    if conversation.kind == Conversation.VISITOR_CHAT:
        return conversation.visitor_name
    family = conversation.family
    return (family.get_full_name() or family.get_username()) if family else ""


def _last_messages(conversation_ids: list[int]) -> dict[int, Message]:
    if not conversation_ids:
        return {}
    latest = Message.objects.filter(conversation=OuterRef("conversation"), send_at__isnull=True).order_by(
        "-created_at", "-pk"
    )
    rows = Message.objects.filter(conversation_id__in=conversation_ids, send_at__isnull=True).filter(
        pk=Subquery(latest.values("pk")[:1])
    )
    return {message.conversation_id: message for message in rows}


def _preview(message: Message | None) -> str:
    if message is None:
        return ""
    if message.is_deleted:
        return ""
    text = " ".join(message.body.split())
    return text[:80] + ("…" if len(text) > 80 else "")


# --- a chat's timeline ----------------------------------------------------------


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


def _answered_subjects(messages: list[Message]) -> dict[int, str]:
    """The subjects of the mails replies by email answer (cleared with the
    mail's content after a year)."""
    ids = {m.in_reply_to_mail_id for m in messages if m.in_reply_to_mail_id and not m.is_deleted}
    if not ids:
        return {}
    return dict(EmailMessage.objects.select_related(None).filter(pk__in=ids).values_list("pk", "subject"))


def bubbles(conversation: Conversation, messages: list[Message], viewer: User, side: str) -> list[Bubble]:
    ids = [m.pk for m in messages]
    reactions: dict[int, list[Reaction]] = defaultdict(list)
    for reaction in Reaction.objects.filter(message_id__in=ids).select_related("user"):
        reactions[reaction.message_id].append(reaction)
    reads = _other_side_reads(conversation, side)
    deliveries = _family_deliveries(conversation, ids) if side == Side.TEAM and not conversation.is_team_chat else {}
    team_reads = _member_reads(conversation) if conversation.is_team_chat else {}
    replies = _reply_counts(ids) if conversation.is_team_chat else {}
    polls = _polls(ids, viewer) if conversation.is_team_chat else {}
    attachments: dict[int, list[Attachment]] = defaultdict(list)
    if conversation.is_team_chat:
        for attachment in Attachment.objects.filter(message_id__in=ids).order_by("pk"):
            attachments[attachment.message_id].append(attachment)
    previews = link_previews([m for m in messages if not m.is_deleted])
    answered = _answered_subjects(messages)
    groups = _group_summaries(conversation, ids) if conversation.is_group and side == Side.TEAM else {}
    saved = (
        dict(SavedMessage.objects.filter(user=viewer, message_id__in=ids).values_list("message_id", "remind_at"))
        if conversation.is_team_chat
        else {}
    )
    mention_names: dict[int, list[str]] = defaultdict(list)
    if conversation.is_team_chat:
        from .services import mention_handles

        for mention in Mention.objects.filter(message_id__in=ids).select_related("user"):
            mention_names[mention.message_id].extend(mention_handles(mention.user))
    now = timezone.now()
    from .services import DELETE_HOURS, EDIT_MINUTES

    result = []
    for message in messages:
        # In a team chat everyone is on the team's side: "mine" is what I wrote.
        mine = message.author_id == viewer.pk if conversation.is_team_chat else message.side == side
        bubble = Bubble(message=message, mine=mine)
        counts: dict[str, list[Reaction]] = defaultdict(list)
        for reaction in reactions[message.pk]:
            counts[reaction.emoji].append(reaction)
        bubble.reactions = [
            (emoji, len(items), any(r.user_id == viewer.pk for r in items))
            for emoji in Reaction.EMOJI
            if (items := counts.get(emoji))
        ]
        if side == Side.TEAM:
            bubble.reacted_by = {
                emoji: [r.user.get_full_name() or r.user.get_username() for r in items]
                for emoji, items in counts.items()
            }
        if mine and not message.is_deleted:
            delivery = deliveries.get(message.pk)
            if conversation.is_team_chat:
                others = [read_at for user_id, read_at in team_reads.items() if user_id != message.author_id]
                bubble.read_count = sum(1 for read_at in others if read_at >= message.created_at)
                bubble.reader_total = len(team_reads) - (1 if message.author_id in team_reads else 0)
                read = bubble.read_count > 0
            else:
                read = any(read_at >= message.created_at for read_at in reads)
            if read:
                bubble.tick = "read"
            elif (
                delivery is not None
                and (delivery.outcome == Delivery.MAILED or delivery.pushed_at)
                and _arrived(delivery)
            ):
                bubble.tick = "delivered"
            else:
                bubble.tick = "sent"
            if side == Side.TEAM and delivery is not None:
                bubble.delivery, bubble.delivery_at = _delivery_line(delivery)
        own = message.author_id == viewer.pk
        bubble.own = own
        bubble.reply_count, bubble.last_reply_at = replies.get(message.pk, (0, None))
        bubble.mention_names = mention_names.get(message.pk, [])
        bubble.team_chat = conversation.is_team_chat
        bubble.poll = polls.get(message.pk)
        bubble.attachments = attachments.get(message.pk, [])
        if message.pk in groups:
            bubble.group, bubble.answers_count = groups[message.pk]
        bubble.previews = previews.get(message.pk, [])
        bubble.answered_subject = answered.get(message.in_reply_to_mail_id or 0, "")
        bubble.saved = message.pk in saved
        bubble.remind_at = saved.get(message.pk)
        bubble.can_edit = (
            own and not message.is_deleted and (now - message.created_at).total_seconds() < (EDIT_MINUTES * 60)
        )
        bubble.can_delete = not message.is_deleted and (
            (own and (now - message.created_at).total_seconds() < DELETE_HOURS * 3600)
            or (side == Side.TEAM and not conversation.is_team_chat)
        )
        result.append(bubble)
    return result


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
    from django.urls import Resolver404, resolve

    from dojos.models import Dojo
    from events.models import Event

    from .templatetags.chat import URL_RE, is_own_url

    wanted: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for message in messages:
        for url in URL_RE.findall(message.body):
            url = url.rstrip(".,;:!?)]}'\"")
            if not is_own_url(url):
                continue
            try:
                match = resolve(urlsplit(url).path)
            except Resolver404:
                continue
            if match.url_name == "event_detail":
                wanted[message.pk].append(("event", int(match.kwargs["event_id"])))
            elif match.url_name == "dojo_detail":
                wanted[message.pk].append(("dojo", int(match.kwargs["dojo_id"])))
    if not wanted:
        return {}
    event_ids = {pk for items in wanted.values() for kind, pk in items if kind == "event"}
    dojo_ids = {pk for items in wanted.values() for kind, pk in items if kind == "dojo"}
    events = {e.pk: e for e in Event.objects.visible().filter(pk__in=event_ids)} if event_ids else {}
    dojos = {d.pk: d for d in Dojo.objects.public().filter(pk__in=dojo_ids)} if dojo_ids else {}
    result: dict[int, list[dict[str, Any]]] = {}
    for message_id, items in wanted.items():
        cards = []
        for kind, pk in dict.fromkeys(items):
            if kind == "event" and pk in events:
                event = events[pk]
                cards.append(
                    {
                        "kind": kind,
                        "title": event.name,
                        "when": event.start_time,
                        "place": event.dojo.name,
                        "url": reverse("event_detail", args=[pk]),
                    }
                )
            elif kind == "dojo" and pk in dojos:
                cards.append(
                    {
                        "kind": kind,
                        "title": dojos[pk].name,
                        "when": None,
                        "place": "",
                        "url": reverse("dojo_detail", args=[pk]),
                    }
                )
        if cards:
            result[message_id] = cards
    return result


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
    for delivery in Delivery.objects.filter(message_id__in=ids).select_related("mail"):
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
    return {d.message_id: d for d in rows.select_related("mail")}


def _arrived(delivery: Delivery) -> bool:
    return delivery.pushed_at is not None or (
        delivery.mail is not None and delivery.mail.status == EmailMessage.Status.SENT
    )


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


# --- search ---------------------------------------------------------------------------

SEARCH_LIMIT = 50


def readable_conversation_ids(user: User) -> list[int]:
    """Every chat `user` may read, for search: their family's dojo chats and
    groups, and as a team member the dojo chats and groups of their dojos and
    the team chats they're in."""
    ids = set(family_chats(user).values_list("pk", flat=True))
    ids |= set(family_groups(user).values_list("pk", flat=True))
    team_ids = access.team_dojo_ids(user)
    ids |= set(
        Conversation.objects.filter(
            dojo_id__in=team_ids,
            kind__in=[Conversation.DOJO_CHAT, Conversation.VISITOR_CHAT, *Conversation.GROUP_KINDS],
        ).values_list("pk", flat=True)
    )
    ids |= set(team_space_chats(user).values_list("pk", flat=True))
    return list(ids)


def search(
    user: User,
    text: str,
    *,
    conversation_id: int | None = None,
    author: str = "",
    with_files: bool = False,
) -> list[Message]:
    """Messages `user` may read whose text contains `text` (case doesn't
    matter), newest first: never a deleted or scheduled one, never a chat
    they can't open. A plain search on the text: messages are kept a year,
    so a full-text index isn't needed (and InnoDB's only sees committed rows)."""
    ids = readable_conversation_ids(user)
    if conversation_id is not None:
        ids = [pk for pk in ids if pk == conversation_id]
    if not ids:
        return []
    found = Message.objects.filter(
        conversation_id__in=ids, deleted_at__isnull=True, send_at__isnull=True
    ).select_related("conversation__dojo", "conversation__family")
    text = text.strip()
    if text:
        found = found.filter(body__icontains=text)
    if author.strip():
        found = found.filter(author_name__icontains=author.strip())
    if with_files:
        found = found.filter(attachments__isnull=False).distinct()
    if not (text or author.strip() or with_files):
        return []
    return list(found.order_by("-created_at", "-pk")[:SEARCH_LIMIT])
