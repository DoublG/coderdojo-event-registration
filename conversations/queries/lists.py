"""The chat list: the chats someone reads, per section, with their titles, last messages, unread state, pins and archive."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from django.db.models import DateTimeField, Exists, F, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.models import User

from .. import access
from ..models import (
    Conversation,
    Message,
    Participant,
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
    chats = _listed_chats(user, dojo_id)
    every = [c for items in chats.values() for c, _side in items]
    names = direct_names([c.pk for c, _side in chats["direct"]], user)
    last = _last_messages([c.pk for c in every])

    def row(conversation: Conversation, side: str) -> ListRow:
        message = last.get(conversation.pk)
        return ListRow(
            conversation=conversation,
            side=side,
            title=_title(conversation, side, names.get(conversation.pk, "")),
            preview=_preview(message),
            preview_at=message.created_at if message else None,
            unread=bool(getattr(conversation, "unread", False)),
        )

    sections = {key: [row(c, side) for c, side in items] for key, items in chats.items()}
    flags = {
        conversation_id: (pinned, archived)
        for conversation_id, pinned, archived in Participant.objects.filter(
            user=user, conversation_id__in=[c.pk for c in every]
        ).values_list("conversation_id", "pinned", "archived")
    }
    return _with_pins_and_archive(sections, flags)


def _listed_chats(user: User, dojo_id: int | None) -> dict[str, list[tuple[Conversation, str]]]:
    """Each section's chats, in order, with the side the user reads them
    from; only `dojo_id`'s in a dojo's admin area."""
    team_ids = access.team_dojo_ids(user)
    space_ids = access.managed_dojo_ids(user)
    if dojo_id is not None:
        team_ids = [d for d in team_ids if d == dojo_id]
        space_ids = [d for d in space_ids if d == dojo_id]
    latest = F("last_message_at").desc(nulls_last=True)
    family = list(family_chats(user).order_by(latest, "-pk"))
    groups_as_family = list(family_groups(user).order_by("kind", latest))
    if dojo_id is not None:
        family = [c for c in family if c.dojo_id == dojo_id]
        groups_as_family = [c for c in groups_as_family if c.dojo_id == dojo_id]
    space = list(team_space_chats(user, space_ids).order_by(latest, "title", "-pk"))
    as_team = [
        ("team", list(team_chats(user, team_ids).order_by("-needs_answer", "-last_message_at", "-pk"))),
        ("channels", [c for c in space if c.kind == Conversation.TEAM_CHANNEL]),
        ("direct", [c for c in space if c.kind == Conversation.DIRECT]),
    ]
    return {
        "family": [(c, Side.FAMILY) for c in family],
        **{key: [(c, Side.TEAM) for c in items] for key, items in as_team},
        "family_groups": [(c, Side.FAMILY) for c in groups_as_family],
        "team_groups": [(c, Side.TEAM) for c in team_groups(user, team_ids).order_by("kind", latest)],
    }


def _with_pins_and_archive(
    sections: dict[str, list[ListRow]], flags: dict[int, tuple[bool, bool]]
) -> dict[str, list[ListRow]]:
    """Someone's own pins and archive: pinned chats on top, archived ones in
    their own section, out of the others."""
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


def _title(conversation: Conversation, side: str, direct_name: str) -> str:
    """A chat's name for someone on `side`; a direct message's is the other
    members' names (`direct_names`)."""
    kind = conversation.kind
    if kind == Conversation.ANNOUNCEMENTS:
        return str(_("Announcements"))
    if kind == Conversation.ANNOUNCEMENT_GROUP:
        return conversation.title
    if kind == Conversation.TEAM_CHANNEL:
        return f"#{conversation.title}"
    if kind == Conversation.DIRECT:
        return direct_name
    if side == Side.FAMILY:
        return conversation.dojo.name
    if kind == Conversation.VISITOR_CHAT:
        return conversation.visitor_name
    family = conversation.family
    return (family.get_full_name() or family.get_username()) if family else ""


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


def log_titles(conversations: list[Conversation]) -> dict[int, str]:
    """The chats' names as the organisation's chat log shows them: as the
    team sees them, a direct message named after all its members (the
    reader isn't one of them). One query for the direct messages."""
    direct_ids = [c.pk for c in conversations if c.kind == Conversation.DIRECT]
    names: dict[int, list[str]] = defaultdict(list)
    if direct_ids:
        rows = (
            Participant.objects.filter(conversation_id__in=direct_ids, left_at__isnull=True)
            .select_related("user")
            .order_by("user__first_name", "user__last_name")
        )
        for participant in rows:
            names[participant.conversation_id].append(participant.user.team_name)
    return {c.pk: _title(c, Side.TEAM, ", ".join(names.get(c.pk, []))) for c in conversations}


def chat_title(conversation: Conversation, viewer: User, side: str) -> str:
    """The open chat's name for `viewer`."""
    direct = direct_names([conversation.pk], viewer) if conversation.kind == Conversation.DIRECT else {}
    return _title(conversation, side, direct.get(conversation.pk, ""))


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
