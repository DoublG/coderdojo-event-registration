"""Team chats (#team, a session's channel, picked channels, direct messages), Announcements and announcement groups: who's in them, kept in step with the dojo."""

from datetime import datetime
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.models import Ninja, User
from dojos.models import Dojo
from events.models import Event

from .. import access
from ..models import Conversation, Participant, Side
from .base import ConversationError
from .unread import clear_unread

if TYPE_CHECKING:
    from collections.abc import Iterable

    from django.db.models import QuerySet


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
