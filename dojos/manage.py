"""The organisation dashboard's Dojos pages (DATA_MODEL.md §34), in the
Dojos area (accounts.organisation.Area.DOJOS, the `admin` role).

*All dojos* (`/manage/dojos/`): every dojo, organisation dojos and drafts
included, with its status, province, champion, team size and next session,
searchable by the dojo's name or place or a team member's name or address.
A page per dojo (`/manage/dojos/<id>/`) shows who's linked to it: the team
(champion, mentors, youth mentors, with each adult's background check),
the open join requests and former members, plus temporary access to the
dojo's admin area (dojos.temporary_access): asking for it, ending it, and
who had it before.

The pages show the team and their contact details, never children's
details: those stay in the dojo's own admin area, behind temporary access.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Exists, OuterRef, Prefetch, Q, Subquery
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from accounts.organisation import Area, require_area
from events.models import Event

from . import temporary_access
from .forms import DojoAccessForm
from .models import Dojo, DojoAccessGrant, DojoMembership

DOJO_LIST_PAGE_SIZE = 50


def member_dojos():
    """Every real dojo, never an organisation dojo: what the organisation's
    figures count (pages.organisation_overview)."""
    return Dojo.objects.exclude(kind=Dojo.ORGANISATION)


def without_champion():
    """Active member dojos with no active champion."""
    champions = DojoMembership.objects.filter(
        dojo=OuterRef("pk"), role=DojoMembership.CHAMPION, status=DojoMembership.ACTIVE
    )
    return member_dojos().filter(status=Dojo.ACTIVE).exclude(Exists(champions))


def nothing_planned():
    """Active member dojos with no session to come (a draft counts as planned)."""
    coming = Event.objects.filter(dojo=OuterRef("pk"), start_time__gte=timezone.now()).exclude(status=Event.CANCELLED)
    return member_dojos().filter(status=Dojo.ACTIVE).exclude(Exists(coming))


def _temporary_access():
    return Dojo.objects.filter(pk__in=DojoAccessGrant.objects.open().values("dojo"))


# The list's "Needs attention" filter, linked from the organisation's
# overview (pages.organisation_overview, which counts the same dojos).
ATTENTION_FILTERS = {
    "no_champion": without_champion,
    "nothing_planned": nothing_planned,
    "temporary_access": _temporary_access,
}
ATTENTION_CHOICES = [
    ("no_champion", gettext_lazy("Active, without a champion")),
    ("nothing_planned", gettext_lazy("Active, nothing planned")),
    ("temporary_access", gettext_lazy("Someone has temporary access")),
]
ACCESS_HISTORY_LIMIT = 20


def _next_session(now):
    """The start of each dojo's next session that isn't cancelled, drafts
    included (the organisation sees what's being prepared too)."""
    return Subquery(
        Event.objects.filter(dojo=OuterRef("pk"), start_time__gte=now)
        .exclude(status=Event.CANCELLED)
        .order_by("start_time")
        .values("start_time")[:1]
    )


def _champions():
    return Prefetch(
        "memberships",
        queryset=DojoMembership.objects.filter(
            role=DojoMembership.CHAMPION, status=DojoMembership.ACTIVE
        ).select_related("user"),
        to_attr="active_champions",
    )


@login_required
def manage_dojo_list(request):
    """Every dojo, by name, filtered by a search and its status."""
    require_area(request, Area.DOJOS)
    now = timezone.now()
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    dojos = (
        Dojo.objects.select_related("province", "municipality")
        .annotate(
            team_count=Count(
                "memberships",
                filter=Q(
                    memberships__status=DojoMembership.ACTIVE,
                    memberships__role__in=DojoMembership.MANAGER_ROLES,
                ),
                distinct=True,
            ),
            next_session=_next_session(now),
        )
        .prefetch_related(_champions())
        .order_by("name")
    )
    if query:
        people = DojoMembership.objects.filter(
            Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(user__display_name__icontains=query)
            | Q(user__email__icontains=query)
        ).values("dojo_id")
        dojos = dojos.filter(
            Q(name__icontains=query)
            | Q(municipality__name__icontains=query)
            | Q(address__icontains=query)
            | Q(pk__in=people)
        )
    if status in dict(Dojo.STATUS_CHOICES):
        dojos = dojos.filter(status=status)
    else:
        status = ""
    attention = request.GET.get("attention", "")
    if attention in ATTENTION_FILTERS:
        dojos = dojos.filter(pk__in=ATTENTION_FILTERS[attention]().values("pk"))
    else:
        attention = ""
    page = Paginator(dojos, DOJO_LIST_PAGE_SIZE).get_page(request.GET.get("page"))
    # Which dojos on this page you have open temporary access to.
    mine = set(
        DojoAccessGrant.objects.open(now)
        .filter(account=request.user, dojo__in=list(page.object_list))
        .values_list("dojo_id", flat=True)
    )
    for dojo in page.object_list:
        dojo.champion_member = dojo.active_champions[0] if dojo.active_champions else None
        dojo.my_access = dojo.pk in mine
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "dojos/manage/dojo_list.html",
        {
            "active": "dojos",
            "page": page,
            "filter_query": params.urlencode(),
            "query": query,
            "status": status,
            "statuses": Dojo.STATUS_CHOICES,
            "attention": attention,
            "attention_choices": ATTENTION_CHOICES,
        },
    )


def _team(dojo):
    """The dojo's memberships, by status: active (champion, mentors, youth
    mentors), requests, former members."""
    memberships = dojo.memberships.select_related("user")
    role_order = {DojoMembership.CHAMPION: 0, DojoMembership.MENTOR: 1, DojoMembership.YOUTH_MENTOR: 2}
    active = sorted(
        memberships.filter(status=DojoMembership.ACTIVE),
        key=lambda m: (role_order.get(m.role, 3), m.user.team_name.lower()),
    )
    return {
        "active_members": active,
        "requests": memberships.filter(status=DojoMembership.REQUESTED).order_by("created_at"),
        "former_members": memberships.filter(status=DojoMembership.DORMANT).order_by("-left_at"),
    }


@login_required
def manage_dojo_detail(request, dojo_id):
    """One dojo: its details, who's on its team, and temporary access to its
    admin area (ask, end, history). POST asks for access."""
    require_area(request, Area.DOJOS)
    dojo = get_object_or_404(Dojo.objects.select_related("province", "municipality", "created_by"), pk=dojo_id)
    now = timezone.now()
    grant = temporary_access.open_grant(request.user, dojo)
    may_ask = temporary_access.may_ask(request.user)
    form = DojoAccessForm(request.user, request.POST if request.method == "POST" else None, request=request)
    if request.method == "POST" and grant is None and form.is_valid():
        try:
            grant = temporary_access.request_access(request.user, dojo, form.cleaned_data["reason"])
        except temporary_access.DojoAccessError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                _("You have access to the admin area of %(dojo)s until %(until)s.")
                % {"dojo": dojo.name, "until": temporary_access.until_label(grant)},
            )
            return redirect("dojo_dashboard", dojo_id=dojo.id)
    grants = dojo.access_grants.select_related("ended_by")
    next_session = (
        dojo.event_set.filter(start_time__gte=now).exclude(status=Event.CANCELLED).order_by("start_time").first()
    )
    return render(
        request,
        "dojos/manage/dojo_detail.html",
        {
            "active": "dojos",
            "dojo": dojo,
            **_team(dojo),
            "next_session": next_session,
            "sessions_this_year": Event.objects.held()
            .filter(dojo=dojo)
            .filter(start_time__year=now.year, start_time__lt=now)
            .count(),
            "grant": grant,
            "until": temporary_access.until_label(grant) if grant else "",
            "may_ask": may_ask,
            "form": form,
            "hours": temporary_access.ACCESS_HOURS,
            "open_grants": [g for g in grants.open(now) if g.account_id != request.user.pk],
            "history": grants.exclude(pk__in=[g.pk for g in grants.open(now)])[:ACCESS_HISTORY_LIMIT],
        },
    )


@login_required
@require_POST
def manage_dojo_access_end(request, dojo_id, grant_id):
    """Ends an open temporary access now: your own, or (an organisation
    admin with the Dojos area) someone else's. Your own you can also end
    from the dojo's admin area, whatever happened to your area since."""
    dojo = get_object_or_404(Dojo, pk=dojo_id)
    grant = get_object_or_404(DojoAccessGrant.objects.open(), pk=grant_id, dojo=dojo)
    own = grant.account_id == request.user.pk
    if not own:
        require_area(request, Area.DOJOS)
    temporary_access.end(grant, by=request.user, end_reason=DojoAccessGrant.ENDED if own else DojoAccessGrant.REVOKED)
    if own:
        messages.success(request, _("Your access to %(dojo)s has ended.") % {"dojo": dojo.name})
    else:
        messages.success(
            request,
            _("The access of %(name)s to %(dojo)s has ended.") % {"name": grant.account.team_name, "dojo": dojo.name},
        )
    if temporary_access.has_dojos_area(request.user):
        return redirect("manage_dojo_detail", dojo_id=dojo.id)
    return redirect("manage_home")
