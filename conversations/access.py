"""Who may read and write a chat (DATA_MODEL_MESSAGES.md §32, decision 2).

A dojo chat is read by its family and by the dojo's whole team: every active
champion or mentor with a valid background check whose role has
`dojos.access.MESSAGE_FAMILIES`, on a login that meets the sign-in policy.
Never by one volunteer alone, never by a child.

A team chat (a channel, a direct message) is read by its joined members
only, while they're an active champion or mentor of its dojo with a valid
check: not by the rest of the team, not by the champion, never by a youth
mentor or a family.

Every view, the WebSocket consumer and the mail jobs ask here; nothing else
decides it. A chat someone can't read is a 404, the same reasoning as
`dojos.access.require_dojo_access`.
"""

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.db.models import Q, QuerySet
from django.http import Http404, HttpRequest
from django.utils import timezone

from accounts.models import Guardianship, Ninja, User
from dojos.access import MESSAGE_FAMILIES, ROLE_CAPABILITIES, managing_membership
from dojos.models import Dojo, DojoMembership
from events.models import Event, Registration, RegistrationCancellation

from .models import Conversation, Side

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from django.contrib.sessions.backends.base import SessionBase

# A child belongs to a dojo for chat when it's their home dojo, or they had a
# place or a waiting-list spot at one of its sessions in this many days.
REACHABLE_DAYS = 365


def can_chat(user: "User | AnonymousUser") -> bool:
    """Whether `user` has the chat app at all: an active adult account."""
    return bool(user.is_authenticated and user.is_active and not getattr(user, "is_ninja", False))


def is_team(user: "User | AnonymousUser", dojo: Dojo) -> bool:
    """`user` reads `dojo`'s chats with families as its team (the sign-in
    policy is checked per request, see `team_meets_policy`)."""
    if not can_chat(user):
        return False
    membership = managing_membership(user, dojo)
    return membership is not None and MESSAGE_FAMILIES in ROLE_CAPABILITIES[membership.role]


def _valid_check() -> Q:
    """`User.background_check_valid`, as a filter on accounts."""
    return Q(background_check_status=User.CHECK_VALIDATED, background_check_expires_at__gt=timezone.now())


def team_dojo_ids(user: "User | AnonymousUser") -> list[int]:
    """The dojos whose chats with families `user` reads as their team."""
    if not can_chat(user) or not getattr(user, "background_check_valid", False):
        return []
    roles = [role for role, capabilities in ROLE_CAPABILITIES.items() if MESSAGE_FAMILIES in capabilities]
    return list(
        DojoMembership.objects.filter(user=user, status=DojoMembership.ACTIVE, role__in=roles).values_list(
            "dojo_id", flat=True
        )
    )


def is_team_member(user: "User | AnonymousUser", dojo: Dojo) -> bool:
    """`user` is on `dojo`'s team for its team chats: an active champion or
    mentor with a valid check (never a youth mentor)."""
    return can_chat(user) and managing_membership(user, dojo) is not None


def managed_dojo_ids(user: "User | AnonymousUser") -> list[int]:
    """The dojos whose team chats `user` may be in."""
    if not can_chat(user) or not getattr(user, "background_check_valid", False):
        return []
    return list(
        DojoMembership.objects.filter(
            user=user, status=DojoMembership.ACTIVE, role__in=DojoMembership.MANAGER_ROLES
        ).values_list("dojo_id", flat=True)
    )


def is_joined(user: "User | AnonymousUser", conversation: Conversation) -> bool:
    if user.pk is None:
        return False
    return conversation.participants.filter(user_id=user.pk, left_at__isnull=True).exists()


def side_in(user: "User | AnonymousUser", conversation: Conversation) -> str | None:
    """Which side `user` is on in `conversation`, or None when they can't
    read it. The family first: a mentor who is also the family of their own
    dojo's chat is the family there and can't answer it as the team. A team
    chat is its joined members' only."""
    if not can_chat(user):
        return None
    if conversation.is_team_chat:
        if is_team_member(user, conversation.dojo) and is_joined(user, conversation):
            return Side.TEAM
        return None
    if conversation.is_group:
        # The team first here: a champion who's also a parent at their own
        # dojo still posts its Announcements.
        if is_team(user, conversation.dojo):
            return Side.TEAM
        if (
            user.pk is not None
            and conversation.participants.filter(user_id=user.pk, side=Side.FAMILY, left_at__isnull=True).exists()
        ):
            return Side.FAMILY
        return None
    if conversation.family_id is not None and conversation.family_id == user.pk:
        return Side.FAMILY
    if is_team(user, conversation.dojo):
        return Side.TEAM
    return None


def readable_conversation(request: HttpRequest, conversation_id: int) -> tuple[Conversation, str]:
    """The chat and the viewer's side, or a 404: someone without access, or a
    team member whose login doesn't meet the sign-in policy."""
    from accounts.sign_in import meets_requirement

    conversation = Conversation.objects.select_related("dojo", "family").filter(pk=conversation_id).first()
    if conversation is None:
        raise Http404
    side = side_in(request.user, conversation)
    if side is None or (side == Side.TEAM and not meets_requirement(request)):
        raise Http404
    return conversation, side


def can_read_for_session(user: "User | AnonymousUser", session: "SessionBase", conversation: Conversation) -> bool:
    """`side_in` for the WebSocket consumer, where django_otp's middleware
    doesn't run (the session's verification is read directly)."""
    from accounts.sign_in import meets_requirement_for_session

    side = side_in(user, conversation)
    return side == Side.FAMILY or (side == Side.TEAM and meets_requirement_for_session(user, session))


def can_open_with(user: "User | AnonymousUser", dojo: Dojo) -> bool:
    """Whether `user` may start (or open) their family's chat with `dojo`:
    an adult, and an active, public dojo (never an organisation dojo yet)."""
    return can_chat(user) and Dojo.objects.public().filter(pk=dojo.pk).exists()


def reachable_children(dojo: Dojo, now: "datetime | None" = None) -> QuerySet[Ninja]:
    """The children whose families `dojo`'s team may write to first: its home
    dojo children, and those with a place or a waiting-list spot at one of
    its sessions in the last `REACHABLE_DAYS` days (or upcoming)."""
    since = (now or timezone.now()) - timedelta(days=REACHABLE_DAYS)
    booked = Registration.objects.filter(event__dojo=dojo, event__start_time__gte=since).values("ninja_id")
    return Ninja.objects.filter(Q(home_dojo=dojo) | Q(pk__in=booked))


def family_accounts_of(ninja: Ninja) -> QuerySet[User]:
    """The accounts a child's family chat goes to: every parent and legal
    guardian (`RESPONSIBLE_RELATIONS`), each in their own chat."""
    return User.objects.filter(
        pk__in=Guardianship.objects.filter(ninja=ninja, relation__in=Guardianship.RESPONSIBLE_RELATIONS).values(
            "guardian_id"
        ),
        is_active=True,
        account_type=User.ADULT,
    ).order_by("first_name", "last_name", "pk")


def families_of(ninjas: "QuerySet[Ninja]") -> QuerySet[User]:
    """The family accounts of these children: every parent and legal guardian
    with an active adult account."""
    return User.objects.filter(
        pk__in=Guardianship.objects.filter(ninja__in=ninjas, relation__in=Guardianship.RESPONSIBLE_RELATIONS).values(
            "guardian_id"
        ),
        is_active=True,
        account_type=User.ADULT,
    )


def dojo_families(dojo: Dojo) -> QuerySet[User]:
    """Every family of `dojo`, for its Announcements: the parents and legal
    guardians of the children it may reach (`reachable_children`)."""
    return families_of(reachable_children(dojo))


def current_sign_ups(now: "datetime | None" = None) -> QuerySet[Registration]:
    """Places and waiting-list spots at sessions that haven't ended and
    aren't cancelled: what puts a family in a dojo's Announcements."""
    return Registration.objects.filter(event__end_time__gte=now or timezone.now()).exclude(
        event__status=Event.CANCELLED
    )


def current_children(dojo: Dojo, now: "datetime | None" = None) -> QuerySet[Ninja]:
    """The children whose families a dojo's Announcements take in: those
    whose home dojo it is, and those signed up for one of its sessions that
    hasn't ended (`current_sign_ups`). Taking in, not keeping: a family stays
    until it removes the chat itself (or no child of its has anything to do
    with the dojo any more, `linked_children`)."""
    signed_up = current_sign_ups(now).filter(event__dojo=dojo)
    return Ninja.objects.filter(Q(home_dojo=dojo) | Q(pk__in=signed_up.values("ninja_id")))


def linked_children(dojo: Dojo) -> QuerySet[Ninja]:
    """The children with anything to do with `dojo`: its home dojo, or ever
    signed up for one of its sessions (also a place given back, whose
    registration is gone but whose `RegistrationCancellation` stays)."""
    return Ninja.objects.filter(
        Q(home_dojo=dojo)
        | Q(pk__in=Registration.objects.filter(event__dojo=dojo).values("ninja_id"))
        | Q(pk__in=RegistrationCancellation.objects.filter(event__dojo=dojo).values("ninja_id"))
    )


def announcement_families(dojo: Dojo, now: "datetime | None" = None) -> QuerySet[User]:
    """The families `dojo`'s Announcements take in: the parents and legal
    guardians of its `current_children`."""
    return families_of(current_children(dojo, now))


def announcement_dojo_ids(family: User, now: datetime | None = None) -> set[int]:
    """The dojos whose Announcements take `family` in: its children's home
    dojos and the dojos of the sessions they're signed up for, as
    `current_children`."""
    children = reachable_children_of(family)
    signed_up = current_sign_ups(now).filter(ninja__in=children).values_list("event__dojo_id", flat=True)
    homes = children.exclude(home_dojo__isnull=True).values_list("home_dojo_id", flat=True)
    return set(homes) | set(signed_up)


def linked_dojo_ids(family: User) -> set[int]:
    """The dojos `family`'s children have anything to do with, as
    `linked_children`."""
    children = reachable_children_of(family)
    homes = children.exclude(home_dojo__isnull=True).values_list("home_dojo_id", flat=True)
    booked = Registration.objects.filter(ninja__in=children).values_list("event__dojo_id", flat=True)
    given_back = RegistrationCancellation.objects.filter(ninja__in=children).values_list("event__dojo_id", flat=True)
    return set(homes) | set(booked) | set(given_back)


def signed_up_since(family: User, dojo: Dojo, since: datetime, now: "datetime | None" = None) -> bool:
    """Whether one of `family`'s children was signed up for a current session
    of `dojo` after `since`: what brings back Announcements it removed."""
    return (
        current_sign_ups(now)
        .filter(event__dojo=dojo, ninja__in=reachable_children_of(family), created_at__gt=since)
        .exists()
    )


def session_families(event: Event, include_waiting: bool = False) -> QuerySet[User]:
    """The families with a place at `event` (and on its waiting list)."""
    registrations = Registration.objects.filter(event=event)
    if not include_waiting:
        registrations = registrations.filter(waiting_list=False)
    return families_of(Ninja.objects.filter(pk__in=registrations.values("ninja_id")))


def reachable_children_of(family: User) -> QuerySet[Ninja]:
    """A family's own children (as parent or legal guardian)."""
    return Ninja.objects.filter(
        guardianships__guardian=family, guardianships__relation__in=Guardianship.RESPONSIBLE_RELATIONS
    )


def booked_dojo_ids(family: User, now: datetime | None = None) -> list[int]:
    """The dojos a family's children had a place or a waiting-list spot at in
    the last `REACHABLE_DAYS` days (or upcoming)."""
    since = (now or timezone.now()) - timedelta(days=REACHABLE_DAYS)
    return list(
        Registration.objects.filter(ninja__in=reachable_children_of(family), event__start_time__gte=since)
        .values_list("event__dojo_id", flat=True)
        .distinct()
    )


def is_reachable_family(dojo: Dojo, family: User) -> bool:
    """Whether `family` is a parent or legal guardian of a child `dojo`'s team
    may reach, or already wrote to the dojo."""
    if not can_chat(family):
        return False
    if Conversation.objects.filter(dojo=dojo, family=family, kind=Conversation.DOJO_CHAT).exists():
        return True
    return Guardianship.objects.filter(
        guardian=family,
        relation__in=Guardianship.RESPONSIBLE_RELATIONS,
        ninja__in=reachable_children(dojo),
    ).exists()


def team_accounts(dojo: Dojo) -> QuerySet[User]:
    """Everyone who may be in `dojo`'s team chats: active champions and
    mentors with a valid check (never youth mentors)."""
    return User.objects.filter(
        _valid_check(),
        pk__in=dojo.memberships.managers().values("user_id"),
        is_active=True,
        account_type=User.ADULT,
    )


def team_members(dojo: Dojo) -> QuerySet[User]:
    """The accounts reading `dojo`'s chats with families as its team: active
    champions and mentors with a valid background check (`is_team`)."""
    roles = [role for role, capabilities in ROLE_CAPABILITIES.items() if MESSAGE_FAMILIES in capabilities]
    return User.objects.filter(
        _valid_check(),
        pk__in=dojo.memberships.managers().filter(role__in=roles).values("user_id"),
        is_active=True,
        account_type=User.ADULT,
    )
