"""Temporary access to a dojo's admin area for the organisation
(DATA_MODEL.md §34).

An organisation member with the Dojos area (accounts.organisation.Area.DOJOS,
the `admin` role) and a valid background check can open one dojo's admin
area for `ACCESS_HOURS`, without a place on its team: to help a champion,
check a complaint or step in for a dojo whose champion is gone. They ask
for it on the Dojos page (`/manage/dojos/<id>/`) with a reason and their
password (`request_access`). The ask and its end are `DojoAccessGrant`
rows, recorded in the audit log; the dojo's champion and the other
organisation admins get a notification with the reason.

While a grant is open, `dojos.access.require_dojo_access` lets the account
in with the champion's capabilities (`dojos.access.ORGANISATION`) minus what
needs a place on the team (awarding belts and badges, the dojo's chats,
leaving or handing over the team). It checks the grant, the area and the
background check on every request, so access stops at the minute;
`close_expired` (a beat job) records the end.

Views only call these functions; `DojoAccessError` carries a user-facing
message.
"""

from datetime import timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import QuerySet
from django.urls import reverse
from django.utils import timezone
from django.utils.text import Truncator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .models import Dojo, DojoAccessGrant

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser

    from accounts.models import User

ACCESS_HOURS = 12
REASON_IN_NOTIFICATION = 120
BELGIAN_TIME = ZoneInfo("Europe/Brussels")


class DojoAccessError(Exception):
    """A user-facing reason access can't be given or ended."""


def has_dojos_area(user: "User | AnonymousUser") -> bool:
    """May open the organisation dashboard's Dojos pages."""
    from accounts.organisation import Area, has_area

    return has_area(user, Area.DOJOS)


def may_ask(user: "User | AnonymousUser") -> bool:
    """May ask for (and keep using) temporary access: an adult account with
    the Dojos area and a valid background check, like any champion or
    mentor (the admin area shows children's data)."""
    from accounts.models import User

    return (
        user.is_authenticated
        and user.is_active
        and user.account_type == User.ADULT
        and user.background_check_valid
        and has_dojos_area(user)
    )


def open_grant(user: "User | AnonymousUser", dojo: Dojo) -> DojoAccessGrant | None:
    """The account's open grant for `dojo`, or None. Whether it still lets
    the account in is `may_ask` too (dojos.access.require_dojo_access)."""
    if not user.is_authenticated:
        return None
    grant: DojoAccessGrant | None = DojoAccessGrant.objects.open().filter(account=user, dojo=dojo).first()
    return grant


def usable_grant(user: "User | AnonymousUser", dojo: Dojo) -> DojoAccessGrant | None:
    """The open grant that lets `user` into `dojo`'s admin area right now."""
    grant = open_grant(user, dojo)
    if grant is None or not may_ask(user):
        return None
    return grant


def temporary_dojos(user: "User | AnonymousUser") -> QuerySet[Dojo]:
    """The dojos `user` has open temporary access to, by name (the
    management switcher's *Temporary access* group). Empty when the account
    may no longer use it."""
    if not may_ask(user):
        return Dojo.objects.none()
    return (
        Dojo.objects.filter(access_grants__in=DojoAccessGrant.objects.open().filter(account_id=user.pk))
        .distinct()
        .order_by("name")
    )


def until_label(grant: DojoAccessGrant) -> str:
    """The end time as people read it (Belgian time)."""
    return timezone.localtime(grant.expires_at, BELGIAN_TIME).strftime("%H:%M")


def _clear_navigation(user_id: int) -> None:
    from accounts import navigation

    navigation.clear(user_id)


@transaction.atomic
def request_access(user: "User", dojo: Dojo, reason: str | None) -> DojoAccessGrant:
    reason = (reason or "").strip()
    if not has_dojos_area(user):
        raise DojoAccessError(_("Only an organisation admin can ask for access to a dojo."))
    if not user.background_check_valid:
        raise DojoAccessError(
            _("You need a valid background check to open a dojo's pages: they show children's details.")
        )
    if not reason:
        raise DojoAccessError(_("Say why you need access to this dojo."))
    if open_grant(user, dojo) is not None:
        raise DojoAccessError(_("You already have access to this dojo."))
    now = timezone.now()
    grant = DojoAccessGrant.objects.create(
        account=user, dojo=dojo, reason=reason, started_at=now, expires_at=now + timedelta(hours=ACCESS_HOURS)
    )
    _clear_navigation(user.pk)
    transaction.on_commit(lambda: _notify(grant))
    return grant


def _notify(grant: DojoAccessGrant) -> None:
    """The dojo's champion (in the dojo's bell) and every other organisation
    admin (in the organisation's bell) are told, with the reason."""
    from accounts.models import OrganisationRole, User
    from notifications.services import notify

    params = {
        "name": grant.account.team_name,
        "dojo": grant.dojo.name,
        "until": until_label(grant),
        # Notification.text holds 300 characters; the full reason is on the dojo's page.
        "reason": Truncator(grant.reason).chars(REASON_IN_NOTIFICATION),
    }
    champion = grant.dojo.champion
    if champion is not None and champion.pk != grant.account_id:
        notify(
            champion,
            gettext_lazy(
                "%(name)s of the CoderDojo Belgium organisation opened the admin area of %(dojo)s until "
                "%(until)s: %(reason)s"
            ),
            url=reverse("dojo_dashboard", kwargs={"dojo_id": grant.dojo_id}),
            dojo=grant.dojo,
            params=params,
        )
    admins = User.objects.filter(
        organisation_roles__role=OrganisationRole.ADMIN, is_active=True, account_type=User.ADULT
    ).exclude(pk=grant.account_id)
    url = reverse("manage_dojo_detail", kwargs={"dojo_id": grant.dojo_id})
    for admin in admins.distinct():
        notify(
            admin,
            gettext_lazy("%(name)s opened access to %(dojo)s until %(until)s: %(reason)s"),
            url=url,
            params=params,
            organisation=True,
        )


def end(grant: DojoAccessGrant, by: "User | None" = None, end_reason: str = DojoAccessGrant.ENDED) -> DojoAccessGrant:
    """Ends an open grant now: by its holder (ENDED), another organisation
    admin (REVOKED) or the job (EXPIRED, ACCESS_LOST)."""
    if not grant.is_open and end_reason != DojoAccessGrant.EXPIRED:
        raise DojoAccessError(_("This access has already ended."))
    grant.ended_at = min(timezone.now(), grant.expires_at)
    grant.ended_by = by
    grant.end_reason = end_reason
    grant.save(update_fields=["ended_at", "ended_by", "end_reason"])
    _clear_navigation(grant.account_id)
    return grant


def end_all_for(user: "User", end_reason: str = DojoAccessGrant.ACCESS_LOST) -> int:
    """Ends every open grant of the account (it lost its role); how many."""
    grants = list(DojoAccessGrant.objects.open().filter(account=user))
    for grant in grants:
        end(grant, end_reason=end_reason)
    return len(grants)


def close_expired() -> int:
    """Closes every grant whose time is up, and every open grant whose
    account may no longer use it (role, area or background check gone;
    the admin area already refuses it), through save() so the audit log
    records it; returns how many."""
    now = timezone.now()
    closed = 0
    for grant in DojoAccessGrant.objects.filter(ended_at__isnull=True, expires_at__lte=now):
        end(grant, end_reason=DojoAccessGrant.EXPIRED)
        closed += 1
    for grant in DojoAccessGrant.objects.open(now):
        if not may_ask(grant.account):
            end(grant, end_reason=DojoAccessGrant.ACCESS_LOST)
            closed += 1
    return closed
