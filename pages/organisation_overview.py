"""The organisation dashboard's overview (`/manage/`, DATA_MODEL.md §35):
CoderDojo Belgium at a glance, what needs attention, and quick links.

`figures()` is aggregate counts only, never a person, cached for
`FIGURES_TIMEOUT` (a few minutes old is fine for an overview, and the
queries span every dojo). `attention(user)` is live and per area: each item
only for an account that may open the page that deals with it
(accounts.organisation.has_area), and only when there's something to do.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.db.models import Count
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from accounts.models import Guardianship, User
from accounts.organisation import Area, has_area
from core.caching import cached
from dojos.manage import member_dojos, nothing_planned, without_champion
from dojos.models import Dojo, DojoAccessGrant, DojoMembership
from events.models import Event, NinjaEngagement, Registration

from . import province_map

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from django.utils.functional import Promise

FIGURES_KEY = "pages:organisation_overview"
FIGURES_TIMEOUT = 300
UPCOMING_DAYS = 30
REPORTED_CHAT_DAYS = 30
# The engagement stages shown, in this order (aged out and never came aren't
# about how the dojos are doing now).
STAGES = [
    NinjaEngagement.REGULAR,
    NinjaEngagement.OCCASIONAL,
    NinjaEngagement.NEW,
    NinjaEngagement.AT_RISK,
    NinjaEngagement.LAPSED,
]


@dataclass
class Figures:
    built_at: datetime | None = None
    dojos_by_status: dict[str, int] = field(default_factory=dict)  # member dojos (not organisation dojos)
    active_without_champion: int = 0
    active_nothing_planned: int = 0
    provinces: list[tuple[str, int]] = field(default_factory=list)  # active member dojos per province
    without_province: int = 0  # active member dojos whose address gave no province (Brussels, or not geocoded)
    sessions_upcoming: int = 0  # listed sessions in the next UPCOMING_DAYS
    sessions_held_this_year: int = 0
    places_this_year: int = 0  # places (not the waiting list) at this year's sessions so far
    ninjas_this_year: int = 0  # different children who came this year
    stages: dict[str, int] = field(default_factory=dict)  # NinjaEngagement overall rows by stage
    team_members: int = 0  # accounts with an active champion/mentor place at an active member dojo
    families: int = 0  # accounts that are a guardian of a child
    map: province_map.ProvinceMap | None = None  # active member dojos on a map of the provinces

    def status_count(self, status: str) -> int:
        return self.dojos_by_status.get(status, 0)

    @property
    def active_dojos(self) -> int:
        return self.status_count(Dojo.ACTIVE)

    @property
    def draft_dojos(self) -> int:
        return self.status_count(Dojo.DRAFT)

    @property
    def dormant_dojos(self) -> int:
        return self.status_count(Dojo.DORMANT)

    @property
    def archived_dojos(self) -> int:
        return self.status_count(Dojo.ARCHIVED)

    @property
    def stage_rows(self) -> list[tuple[str, int]]:
        """(label, count) per stage, in STAGES order, for templates."""
        labels = dict(NinjaEngagement.STAGE_CHOICES)
        return [(str(labels[stage]), self.stages.get(stage, 0)) for stage in STAGES]


def build() -> Figures:
    now = timezone.now()
    year_start = timezone.localtime(now).replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    by_status = dict(member_dojos().values_list("status").annotate(n=Count("pk")).values_list("status", "n"))
    provinces = list(
        member_dojos()
        .filter(status=Dojo.ACTIVE, province__isnull=False)
        .values_list("province__name")
        .annotate(n=Count("pk"))
        .order_by("-n", "province__name")
        .values_list("province__name", "n")
    )
    held = (
        Event.objects.held()
        .filter(start_time__gte=year_start, start_time__lt=now)
        .exclude(dojo__kind=Dojo.ORGANISATION)
    )
    places = Registration.objects.filter(event__in=held, waiting_list=False)
    stages = dict(
        NinjaEngagement.objects.filter(dojo__isnull=True, stage__in=STAGES)
        .values_list("stage")
        .annotate(n=Count("pk"))
        .values_list("stage", "n")
    )
    return Figures(
        built_at=now,
        dojos_by_status=by_status,
        active_without_champion=without_champion().count(),
        active_nothing_planned=nothing_planned().count(),
        provinces=provinces,
        without_province=by_status.get(Dojo.ACTIVE, 0) - sum(n for _name, n in provinces),
        sessions_upcoming=Event.objects.listed()
        .filter(start_time__gte=now, start_time__lt=now + timedelta(days=UPCOMING_DAYS))
        .exclude(dojo__kind=Dojo.ORGANISATION)
        .count(),
        sessions_held_this_year=held.count(),
        places_this_year=places.count(),
        ninjas_this_year=places.filter(attended=True).values("ninja").distinct().count(),
        stages=stages,
        team_members=User.objects.filter(
            dojo_memberships__status=DojoMembership.ACTIVE,
            dojo_memberships__role__in=DojoMembership.MANAGER_ROLES,
            dojo_memberships__dojo__in=member_dojos().filter(status=Dojo.ACTIVE),
        )
        .distinct()
        .count(),
        families=Guardianship.objects.values("guardian").distinct().count(),
        map=province_map.build(member_dojos().filter(status=Dojo.ACTIVE)),
    )


def figures() -> Figures:
    """The figures, at most FIGURES_TIMEOUT seconds old."""
    return cached(FIGURES_KEY, build, FIGURES_TIMEOUT, name="organisation_overview")


@dataclass
class Attention:
    text: str
    url: str
    action: "str | Promise"


def _dojo_items(user: "User | AnonymousUser") -> list[Attention]:
    items = []
    url = reverse("manage_dojo_list")
    n = without_champion().count()
    if n:
        text = ngettext("%(count)d active dojo has no champion.", "%(count)d active dojos have no champion.", n)
        items.append(Attention(text % {"count": n}, f"{url}?attention=no_champion", _("See the dojos")))
    n = nothing_planned().count()
    if n:
        text = ngettext(
            "%(count)d active dojo has no session planned.", "%(count)d active dojos have no session planned.", n
        )
        items.append(Attention(text % {"count": n}, f"{url}?attention=nothing_planned", _("See the dojos")))
    n = DojoAccessGrant.objects.open().exclude(account_id=user.pk).values("account").distinct().count()
    if n:
        text = ngettext(
            "%(count)d other admin has temporary access to a dojo right now.",
            "%(count)d other admins have temporary access to a dojo right now.",
            n,
        )
        items.append(Attention(text % {"count": n}, f"{url}?attention=temporary_access", _("See the dojos")))
    return items


def _volunteer_items() -> list[Attention]:
    from applications.models import Application

    items = []
    n = User.objects.filter(background_check_status=User.CHECK_SUBMITTED).count()
    if n:
        text = ngettext(
            "%(count)d background check is waiting for a review.",
            "%(count)d background checks are waiting for a review.",
            n,
        )
        items.append(Attention(text % {"count": n}, reverse("manage_check_list"), _("Review")))
    n = Application.objects.filter(status=Application.PENDING).count()
    if n:
        text = ngettext(
            "%(count)d application is waiting for a decision.", "%(count)d applications are waiting for a decision.", n
        )
        items.append(Attention(text % {"count": n}, reverse("manage_application_list"), _("Decide")))
    return items


def _communication_items() -> list[Attention]:
    from mailing.models import EmailMessage

    n = EmailMessage.objects.filter(status=EmailMessage.Status.FAILED).count()
    if not n:
        return []
    text = ngettext("%(count)d mail failed to send.", "%(count)d mails failed to send.", n)
    return [Attention(text % {"count": n}, reverse("manage_mail_queue"), _("Open the mail queue"))]


def _ninja_items() -> list[Attention]:
    from conversations.models import Conversation

    since = timezone.now() - timedelta(days=REPORTED_CHAT_DAYS)
    n = Conversation.objects.filter(reported_at__gte=since).count()
    if not n:
        return []
    text = ngettext(
        "%(count)d chat was reported in the last 30 days.", "%(count)d chats were reported in the last 30 days.", n
    )
    return [Attention(text % {"count": n}, reverse("manage_reported_chats"), _("Read them"))]


def _privacy_items() -> list[Attention]:
    from privacy.retention import champions_needing_attention

    n = len(champions_needing_attention())
    if not n:
        return []
    text = ngettext(
        "%(count)d account can't be deleted until its champion role moves.",
        "%(count)d accounts can't be deleted until their champion role moves.",
        n,
    )
    return [Attention(text % {"count": n}, reverse("manage_privacy"), _("Open Privacy"))]


def attention(user: "User | AnonymousUser") -> list[Attention]:
    """What needs doing, each item only for an account that may open the page
    that deals with it, and only when there's something to do. Live."""
    items: list[Attention] = []
    if has_area(user, Area.DOJOS):
        items += _dojo_items(user)
    if has_area(user, Area.VOLUNTEERS):
        items += _volunteer_items()
    if has_area(user, Area.COMMUNICATION):
        items += _communication_items()
    if has_area(user, Area.NINJAS):
        items += _ninja_items()
    if has_area(user, Area.PRIVACY):
        items += _privacy_items()
    return items
