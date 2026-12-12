"""Who may use a dojo's admin area (dojos/templates/dojos/_admin_base.html),
and what they may do there.

Access comes from an **active** dojo membership (dojos.DojoMembership) in
one of the two managing roles, held by an account whose background check
is valid:

- CHAMPION — the dojo's owner; exactly one per dojo.
- MENTOR — an adult helper on the dojo's team.

Youth mentors (ninjas helping at sessions) are on the team and the team
pages, but never get admin access: the dashboard shows other children's
details. Requested and dormant memberships grant nothing.

The organisation can also get in without a place on the team: temporary
access (dojos.temporary_access, DATA_MODEL.md §34), asked for on the
organisation dashboard's Dojos page by someone with the Dojos area and a
valid background check, 12 hours at a time. It acts as the ORGANISATION
role: the champion's capabilities minus what needs a place on the team
(TEAM_ONLY_CAPABILITIES), and `DojoAccess.membership` is None.

Each role maps to a set of capabilities (ROLE_CAPABILITIES). Views ask for
the capability they need via require_dojo_access(); templates check
`dojo_access.can_<capability>` to hide what the viewer can't use. To
restrict mentors, remove capabilities from ROLE_CAPABILITIES[MENTOR] —
nothing else needs to change. Transferring the champion role is never a
capability: only the champion can do it (DojoAccess.is_champion).
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from django.http import Http404, HttpRequest
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _

from .models import Dojo, DojoAccessGrant, DojoMembership

if TYPE_CHECKING:  # accounts imports this module; only the types are needed here
    from django.contrib.auth.models import AnonymousUser

    from accounts.models import User

CHAMPION = DojoMembership.CHAMPION
MENTOR = DojoMembership.MENTOR
# Temporary access for the organisation (dojos.temporary_access): never a
# membership role, only a DojoAccess role.
ORGANISATION = "organisation"
ROLE_LABELS = {CHAMPION: _("Champion"), MENTOR: _("Mentor"), ORGANISATION: _("Organisation, temporary access")}

# Capabilities. Every role with *any* access can open the dashboard, see
# the events list and use the notification bell; these gate the rest.
TAKE_ATTENDANCE = "take_attendance"
MANAGE_EVENTS = "manage_events"  # create/edit events, change their status
EDIT_SETTINGS = "edit_settings"  # dojo_manage (the dojo's public profile)
MANAGE_TEAM = "manage_team"  # accept/decline join requests, add/remove mentors, promote youth mentors
AWARD_BELTS = "award_belts"  # award a ninja a belt (redesign phase 5)
AWARD_BADGES = "award_badges"  # award a ninja a one-off badge (the organisation defines them)
MANAGE_LIFECYCLE = "manage_lifecycle"  # launch / dormant / archive / reopen the dojo
POST_UPDATES = "post_updates"  # post/delete the "From this dojo" updates (content.Announcement)
# See a child's allergies or notes (Ninja.allergies_notes, health data) on the
# attendance list of a session they have a confirmed place at.
VIEW_HEALTH_NOTES = "view_health_notes"
# Make, revoke and renew the dojo's API clients (api.models.DojoApiClient):
# they act for the whole dojo, so only its champion.
MANAGE_API = "manage_api"
# Write and send the dojo's own mail to its families (campaigns.dojo_views,
# DATA_MODEL.md §25): it speaks for the whole dojo, so only its champion.
SEND_MAIL = "send_mail"
# Open the reports the organisation shares with dojos, on this dojo's own
# figures (reports, DATA_MODEL_REPORTS.md §30): only its champion (decided
# 11 October 2026).
VIEW_REPORTS = "view_reports"
# Chat with the dojo's families (conversations, DATA_MODEL_MESSAGES.md §32):
# read and answer the dojo chats, write to a family first. Every chat with a
# family is the whole team's, never one volunteer's.
MESSAGE_FAMILIES = "message_families"
# Remove a child's place or waiting-list spot for the family (they phoned or
# mailed) and give a free place to a waiting child (Dojo.waitlist_mode), on
# the session's Registrations page (dojos.views.registrations).
MANAGE_REGISTRATIONS = "manage_registrations"
ALL_CAPABILITIES = frozenset(
    {
        TAKE_ATTENDANCE,
        MANAGE_EVENTS,
        EDIT_SETTINGS,
        MANAGE_TEAM,
        AWARD_BELTS,
        AWARD_BADGES,
        MANAGE_LIFECYCLE,
        POST_UPDATES,
        VIEW_HEALTH_NOTES,
        MANAGE_API,
        SEND_MAIL,
        VIEW_REPORTS,
        MESSAGE_FAMILIES,
        MANAGE_REGISTRATIONS,
    }
)

ROLE_CAPABILITIES = {
    CHAMPION: ALL_CAPABILITIES,
    # Mentors can do everything for day-to-day running and team management;
    # the dojo's lifecycle (launching it, making it dormant, archiving,
    # reopening) stays with its champion, and so do the children's health
    # notes (the family forms tell parents only the champion, and the
    # organisation during temporary access, see them), the
    # dojo's API clients, its mail to the families and the shared reports.
    MENTOR: ALL_CAPABILITIES - {MANAGE_LIFECYCLE, VIEW_HEALTH_NOTES, MANAGE_API, SEND_MAIL, VIEW_REPORTS},
}
# What needs a place on the team, so never comes with temporary access:
# a belt or badge is awarded as a team membership (events.awards), and the
# dojo's chats are read by its team's members (conversations.access). The
# organisation has its own pages for both (Assign awards, the Chat log).
TEAM_ONLY_CAPABILITIES = frozenset({AWARD_BELTS, AWARD_BADGES, MESSAGE_FAMILIES})
# Temporary access (DATA_MODEL.md §34, decided 9 December 2026): the
# champion's capabilities, health notes included, minus the team-only ones.
ROLE_CAPABILITIES[ORGANISATION] = ALL_CAPABILITIES - TEAM_ONLY_CAPABILITIES


@dataclass(frozen=True)
class DojoAccess:
    dojo: Dojo
    role: str
    membership: DojoMembership | None
    # The open temporary access this request came in on (role ORGANISATION).
    grant: DojoAccessGrant | None = None

    @property
    def role_label(self) -> str:
        return str(ROLE_LABELS[self.role])

    @property
    def on_team(self) -> bool:
        """Has a place on the team (not temporary access): what leaving,
        handing over the team and a session's "Your part" need."""
        return self.membership is not None

    @property
    def is_temporary(self) -> bool:
        return self.grant is not None

    @property
    def sees_whole_team(self) -> bool:
        """Sees what concerns the whole team (everyone's background
        checks on the dashboard): the champion, and the organisation."""
        return self.role in (CHAMPION, ORGANISATION)

    @property
    def is_champion(self) -> bool:
        return self.role == CHAMPION

    def can(self, capability: str) -> bool:
        return capability in ROLE_CAPABILITIES[self.role]

    # Template-friendly shortcuts (templates can't call can() with an argument).
    @property
    def can_take_attendance(self) -> bool:
        return self.can(TAKE_ATTENDANCE)

    @property
    def can_manage_events(self) -> bool:
        return self.can(MANAGE_EVENTS)

    @property
    def can_edit_settings(self) -> bool:
        return self.can(EDIT_SETTINGS)

    @property
    def can_manage_team(self) -> bool:
        return self.can(MANAGE_TEAM)

    @property
    def can_award_belts(self) -> bool:
        return self.can(AWARD_BELTS)

    @property
    def can_award_badges(self) -> bool:
        return self.can(AWARD_BADGES)

    @property
    def can_manage_lifecycle(self) -> bool:
        return self.can(MANAGE_LIFECYCLE)

    @property
    def can_post_updates(self) -> bool:
        return self.can(POST_UPDATES)

    @property
    def can_view_health_notes(self) -> bool:
        return self.can(VIEW_HEALTH_NOTES)

    @property
    def can_manage_api(self) -> bool:
        return self.can(MANAGE_API)

    @property
    def can_send_mail(self) -> bool:
        return self.can(SEND_MAIL)

    @property
    def can_view_reports(self) -> bool:
        return self.can(VIEW_REPORTS)

    @property
    def can_message_families(self) -> bool:
        return self.can(MESSAGE_FAMILIES)

    @property
    def can_manage_registrations(self) -> bool:
        return self.can(MANAGE_REGISTRATIONS)


def managing_membership(user: "User | AnonymousUser", dojo: Dojo) -> DojoMembership | None:
    """The user's active champion/mentor membership at `dojo`, or None —
    also None when their background check isn't valid."""
    if not user.is_authenticated or not user.background_check_valid:
        return None
    membership: DojoMembership | None = dojo.memberships.managers().filter(user=user).first()
    return membership


def dojo_role(user: "User | AnonymousUser", dojo: Dojo) -> str | None:
    """CHAMPION, MENTOR or None."""
    membership = managing_membership(user, dojo)
    return membership.role if membership else None


def accessible_dojos(user: "User | AnonymousUser") -> QuerySet[Dojo]:
    """Every dojo whose admin area this user may open, by name — what the
    admin sidebar's dojo switcher lists. Includes draft/dormant/archived
    dojos: their team still needs to set them up or bring them back."""
    if not user.is_authenticated or not user.background_check_valid:
        return Dojo.objects.none()
    return (
        Dojo.objects.filter(
            memberships__user=user,
            memberships__status=DojoMembership.ACTIVE,
            memberships__role__in=DojoMembership.MANAGER_ROLES,
        )
        .distinct()
        .order_by("name")
    )


def require_dojo_access(request: HttpRequest, dojo_id: int, capability: str | None = None) -> DojoAccess:
    """The one way an admin-area view resolves its dojo. No role at all is a
    404, not a 403, so a guessed id doesn't even confirm another dojo
    exists (same reasoning as accounts._get_own_ninja). A role that lacks
    `capability` is a 403: they already know the dojo, they just can't do
    this part. A login below the organisation's sign-in policy
    (accounts.sign_in) gets a 404 too. Without a team place, an open
    temporary access (dojos.temporary_access) lets the organisation in."""
    from accounts.sign_in import meets_requirement

    from .temporary_access import usable_grant

    dojo = get_object_or_404(Dojo, id=dojo_id)
    if not meets_requirement(request):
        raise Http404
    membership = managing_membership(request.user, dojo)
    if membership is not None:
        access = DojoAccess(dojo=dojo, role=membership.role, membership=membership)
    else:
        grant = usable_grant(request.user, dojo)
        if grant is None:
            raise Http404
        access = DojoAccess(dojo=dojo, role=ORGANISATION, membership=None, grant=grant)
    if capability is not None and not access.can(capability):
        raise PermissionDenied
    return access


def is_approved_mentor(user: "User") -> bool:
    """Whether `user` may ask to join a dojo's team, or be added to one: an
    adult account with an approved mentor (or champion) application and a
    valid background check — see applications.services."""
    from applications.services import is_approved_mentor as _is_approved_mentor

    return _is_approved_mentor(user)
