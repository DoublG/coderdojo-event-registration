"""Who runs a session (`Event.team`) and how they get on it (DATA_MODEL.md
§4, "Session team invitations").

Two ways onto a session's team:

- **Invited** (`set_team`, from the session form): picking someone on the
  form invites them by mail (`TeamInvitation`); only their *yes*
  (`accept`) puts them on `Event.team`, the team that's shown with the
  session. Picking yourself, or picking for a session that already started
  or is cancelled (recording who ran it), puts them on straight away.
- **On their own** (`join_team`): a champion or mentor of the dojo puts
  themselves on whenever they like; an invitation is never needed, and one
  they had (open, declined or withdrawn) counts as accepted.

Taking someone off the form takes them off the team and withdraws an open
invitation. `TeamError` carries a message for the person.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from notifications.services import notify

from .models import Event, TeamInvitation

if TYPE_CHECKING:
    from django.utils.functional import Promise

    from accounts.models import User
    from dojos.models import DojoMembership


class TeamError(Exception):
    """Someone can't join, leave or answer for this session, with a message."""


@dataclass
class TeamChange:
    """What a save of the session form did to its team, for the page's message."""

    invited: list["DojoMembership"] = field(default_factory=list)
    added: list["DojoMembership"] = field(default_factory=list)
    removed: list["DojoMembership"] = field(default_factory=list)
    withdrawn: list["DojoMembership"] = field(default_factory=list)


def takes_invitations(event: Event) -> bool:
    """Whether picking someone for this session invites them: it hasn't
    started and isn't cancelled. Otherwise the form records who ran it."""
    return event.status != Event.CANCELLED and event.start_time > timezone.now()


def chosen(event: Event) -> list["DojoMembership"]:
    """Who the session form shows ticked: the team plus the open invitations."""
    from dojos.models import DojoMembership

    pending = event.team_invitations.filter(status=TeamInvitation.INVITED).values("membership_id")
    return list(DojoMembership.objects.filter(Q(pk__in=pending) | Q(pk__in=event.team.values("pk"))))


def answers(event: Event) -> dict[int, str]:
    """Per membership id, where it stands for this session: "on_team", or its
    invitation's status (invited, declined); the session form's labels."""
    states = dict(
        event.team_invitations.filter(status__in=[TeamInvitation.INVITED, TeamInvitation.DECLINED]).values_list(
            "membership_id", "status"
        )
    )
    states.update(dict.fromkeys(event.team.values_list("pk", flat=True), "on_team"))
    return states


@dataclass
class Overview:
    """The session page's Team card: who's on it, who hasn't answered, who said no."""

    on_team: list["DojoMembership"]
    waiting: list[TeamInvitation]
    declined: list[TeamInvitation]


def overview(event: Event) -> Overview:
    invitations = list(
        event.team_invitations.filter(status__in=[TeamInvitation.INVITED, TeamInvitation.DECLINED]).order_by(
            "invited_at"
        )
    )
    on_team = list(event.team.select_related("user").order_by("role", "user__first_name"))
    on_team_ids = {membership.pk for membership in on_team}
    return Overview(
        on_team=on_team,
        waiting=[
            invitation
            for invitation in invitations
            if invitation.status == TeamInvitation.INVITED and invitation.membership_id not in on_team_ids
        ],
        declined=[
            invitation
            for invitation in invitations
            if invitation.status == TeamInvitation.DECLINED and invitation.membership_id not in on_team_ids
        ],
    )


def set_team(event: Event, picked: Iterable["DojoMembership"], by: "User") -> TeamChange:
    """The session form's team field saved: invite the newly picked (or add
    them, see the module docstring), take off the unpicked and withdraw their
    open invitations. Someone already on the team, or already invited, is
    left alone, so saving the form twice mails nobody twice."""
    change = TeamChange()
    picked_ids = {membership.pk: membership for membership in picked}
    on_team = {membership.pk: membership for membership in event.team.all()}
    pending = {
        invitation.membership_id: invitation
        for invitation in event.team_invitations.filter(status=TeamInvitation.INVITED)
    }
    direct = not takes_invitations(event)
    with transaction.atomic():
        for pk, membership in picked_ids.items():
            if pk in on_team or pk in pending:
                continue
            if direct or membership.user_id == by.pk:
                _add(event, membership)
                change.added.append(membership)
            else:
                invite(event, membership, by)
                change.invited.append(membership)
        for pk, membership in on_team.items():
            if pk not in picked_ids:
                event.team.remove(membership)
                TeamInvitation.objects.filter(event=event, membership=membership).update(
                    status=TeamInvitation.WITHDRAWN, answered_at=timezone.now()
                )
                change.removed.append(membership)
        for pk, invitation in pending.items():
            if pk not in picked_ids:
                invitation.status = TeamInvitation.WITHDRAWN
                invitation.answered_at = timezone.now()
                invitation.save(update_fields=["status", "answered_at"])
                change.withdrawn.append(invitation.membership)
    return change


def invite(event: Event, membership: "DojoMembership", by: "User") -> TeamInvitation:
    """Invite one member of the dojo's team to run the session: an open
    invitation and a mail (after commit) with a link to answer. Inviting again
    after a no or a withdrawal reuses the row and mails again."""
    from dojos.models import DojoMembership

    if membership.dojo_id != event.dojo_id or membership.status != DojoMembership.ACTIVE:
        raise TeamError(_("%(name)s isn't on this dojo's team.") % {"name": membership.name})
    if not takes_invitations(event):
        raise TeamError(_("This session has started or is cancelled: there's nobody to invite any more."))
    invitation, _created = TeamInvitation.objects.update_or_create(
        event=event,
        membership=membership,
        defaults={
            "status": TeamInvitation.INVITED,
            "invited_by": by,
            "invited_at": timezone.now(),
            "answered_at": None,
        },
    )
    transaction.on_commit(lambda: _tell_invited(invitation.pk))
    return invitation


def _tell_invited(invitation_id: int) -> None:
    """The invitation's mail, and for a champion or mentor a notification in
    the dojo's admin area too."""
    from dojos.models import DojoMembership
    from mailing.automated import team_invitation_mail

    invitation = TeamInvitation.objects.filter(pk=invitation_id, status=TeamInvitation.INVITED).first()
    if invitation is None:
        return
    team_invitation_mail(invitation)
    if invitation.membership.role in DojoMembership.MANAGER_ROLES:
        notify(
            invitation.membership.user,
            gettext_lazy("You're invited to the team of %(event)s on %(day)s."),
            url=reverse("team_invitation", kwargs={"invitation_id": invitation.pk}),
            dojo=invitation.event.dojo,
            params={"event": invitation.event.name, "day": _day(invitation.event)},
        )


def accept(invitation: TeamInvitation, user: "User") -> None:
    """The invited person says yes: on the session's team from now on."""
    _check_answer(invitation, user)
    with transaction.atomic():
        _add(invitation.event, invitation.membership)
        _answer(invitation, TeamInvitation.ACCEPTED)
    _tell_inviter(invitation, gettext_lazy("%(name)s will help at %(event)s on %(day)s."))


def decline(invitation: TeamInvitation, user: "User") -> None:
    """The invited person says no: the invitation closes, nothing else changes."""
    _check_answer(invitation, user)
    _answer(invitation, TeamInvitation.DECLINED)
    _tell_inviter(invitation, gettext_lazy("%(name)s can't help at %(event)s on %(day)s."))


def join_team(event: Event, membership: "DojoMembership") -> bool:
    """A champion or mentor of the dojo puts themselves on a session's team
    (no invitation needed; an open one counts as accepted). Only for a
    session that hasn't started and isn't cancelled. Whether it changed
    anything."""
    _check_can_change_team(event, membership)
    if event.team.filter(pk=membership.pk).exists():
        return False
    with transaction.atomic():
        _add(event, membership)
    return True


def leave_team(event: Event, membership: "DojoMembership") -> bool:
    """The same member takes themselves off the session's team again."""
    _check_can_change_team(event, membership)
    if not event.team.filter(pk=membership.pk).exists():
        return False
    event.team.remove(membership)
    TeamInvitation.objects.filter(event=event, membership=membership).update(
        status=TeamInvitation.DECLINED, answered_at=timezone.now()
    )
    return True


SELF_ACTIONS = ("join", "leave", "accept", "decline")


def act_for_self(event: Event, membership: "DojoMembership", user: "User", action: str) -> bool:
    """A champion or mentor's own button on a session's page (its public
    page or its admin page): put themselves on or off the team, or answer
    their invitation. Whether it changed anything."""
    if action in ("accept", "decline"):
        invitation = open_invitation(event, membership)
        if invitation is None:
            raise TeamError(_("There's no invitation to answer any more."))
        (accept if action == "accept" else decline)(invitation, user)
        return True
    if action == "join":
        return join_team(event, membership)
    if action == "leave":
        return leave_team(event, membership)
    raise TeamError(_("Unknown action."))


def public_team(event: Event) -> list["DojoMembership"]:
    """The team the session's public page shows: who said yes (`Event.team`)
    and lets their profile be shown (`User.show_on_team_pages`, the same
    choice as the dojo's team page), the champion first, then mentors and
    youth mentors."""
    return list(
        event.team.filter(user__show_on_team_pages=True)
        .select_related("user__ninja")
        .order_by("role", "user__first_name")
    )


def open_invitation(event: Event, membership: "DojoMembership") -> TeamInvitation | None:
    """The member's invitation to this session that's still to be answered."""
    invitation = event.team_invitations.filter(membership=membership, status=TeamInvitation.INVITED).first()
    return invitation if invitation and invitation.is_open else None


def _add(event: Event, membership: "DojoMembership") -> None:
    """On the team, whatever their invitation said: an invitation is never
    needed, so joining after a no or a withdrawal counts too."""
    event.team.add(membership)
    TeamInvitation.objects.filter(event=event, membership=membership).exclude(status=TeamInvitation.ACCEPTED).update(
        status=TeamInvitation.ACCEPTED, answered_at=timezone.now()
    )


def _answer(invitation: TeamInvitation, status: str) -> None:
    invitation.status = status
    invitation.answered_at = timezone.now()
    invitation.save(update_fields=["status", "answered_at"])


def _check_answer(invitation: TeamInvitation, user: "User") -> None:
    from dojos.models import DojoMembership

    if invitation.membership.user_id != user.pk:
        raise TeamError(_("This invitation is for someone else."))
    if invitation.status == TeamInvitation.WITHDRAWN:
        raise TeamError(_("The team withdrew this invitation."))
    if invitation.status != TeamInvitation.INVITED:
        raise TeamError(_("You already answered this invitation."))
    if not invitation.is_open:
        raise TeamError(_("This session has started or is cancelled."))
    if invitation.membership.status != DojoMembership.ACTIVE:
        raise TeamError(_("You're not on this dojo's team any more."))


def _tell_inviter(invitation: TeamInvitation, text: "str | Promise") -> None:
    inviter = invitation.invited_by
    if inviter is None or inviter.pk == invitation.membership.user_id:
        return
    notify(
        inviter,
        text,
        url=reverse(
            "dojo_event_detail", kwargs={"dojo_id": invitation.event.dojo_id, "event_id": invitation.event_id}
        ),
        dojo=invitation.event.dojo,
        params={"name": invitation.membership.name, "event": invitation.event.name, "day": _day(invitation.event)},
    )


def _day(event: Event) -> str:
    return timezone.localtime(event.start_time).strftime("%d/%m/%Y")


def _check_can_change_team(event: Event, membership: "DojoMembership") -> None:
    if membership.dojo_id != event.dojo_id or membership.status != membership.ACTIVE:
        raise TeamError(_("You're not on this dojo's team."))
    if membership.role not in membership.MANAGER_ROLES:
        raise TeamError(_("Only the champion and mentors can put themselves on a session's team."))
    if event.status == Event.CANCELLED:
        raise TeamError(_("This session is cancelled."))
    if event.start_time <= timezone.now():
        raise TeamError(_("This session has already started."))
