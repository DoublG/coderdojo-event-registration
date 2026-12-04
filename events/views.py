from datetime import timedelta
from itertools import groupby

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts.models import Ninja
from content.cache import promotions_showing
from content.models import FAQ, Promotion
from core.caching import cached
from dojos.access import dojo_role, managing_membership
from dojos.models import Dojo, DojoMembership

from . import registrations, session_team
from .forms import AGE_RANGES, DOJO_ORGANISATION, EventSearchForm, SignUpForm
from .models import Event, Registration, TeamInvitation
from .search import (
    EVENT_LIST_CACHE_TIMEOUT,
    EVENT_LIST_FIRST_PAGE_KEY,
    WIDGET_PAGE_SIZE,
    filter_by_place,
    upcoming_available_events,
)

RESULTS_PER_PAGE = 20


def _cluster_by_dojo_per_day(events):
    """Reorder a start_time-ordered list so a day's events for the same dojo sit together.

    Each day's slice is regrouped by dojo with a stable sort: a dojo's
    events keep their relative order, and the groups themselves keep the
    order their first event of the day appeared in, so the result still
    reads top-to-bottom as "roughly chronological, same dojo kept
    together" rather than being resorted by dojo. Lets the template show a
    small same-dojo grouping indicator (events/partials/_event_results_page.html).
    """
    result = []
    for _day, day_events in groupby(events, key=lambda event: event.start_time.date()):
        groups = {}
        for event in day_events:
            groups.setdefault(event.dojo_id, []).append(event)
        for dojo_events in groups.values():
            result.extend(dojo_events)
    return result


def event_list(request):
    form = EventSearchForm(request.GET)
    now = timezone.now()

    events = Event.objects.listed().filter(start_time__gte=now).select_related("dojo").with_confirmed_count()
    if form.is_valid():
        dojo = form.cleaned_data.get("dojo")
        if dojo == DOJO_ORGANISATION:
            events = events.filter(dojo__kind=Dojo.ORGANISATION)
        elif dojo:
            events = events.filter(dojo=dojo)

        location = form.cleaned_data.get("location")
        if location:
            # Near the place typed: the session's own location, else its dojo's.
            events = filter_by_place(events, location)

        date_bucket = form.cleaned_data.get("date")
        if date_bucket == "week":
            events = events.filter(start_time__lt=now + timedelta(days=7))
        elif date_bucket == "month":
            events = events.filter(start_time__lt=now + timedelta(days=30))

        language = form.cleaned_data.get("language")
        if language:
            events = events.filter(dojo__languages__contains=[language])

        age_bucket = form.cleaned_data.get("age")
        if age_bucket in AGE_RANGES:
            lo, hi = AGE_RANGES[age_bucket]
            events = events.filter(Q(min_age__isnull=True) | Q(min_age__lte=hi)).filter(
                Q(max_age__isnull=True) | Q(max_age__gte=lo)
            )

        pathway = form.cleaned_data.get("pathway")
        if pathway:
            events = events.filter(pathways=pathway)

    events = events.order_by("start_time")

    def fetch_page(page_number):
        paginator = Paginator(events, RESULTS_PER_PAGE)
        page = paginator.get_page(page_number)
        return {
            "events": _cluster_by_dojo_per_day(list(page.object_list)),
            "total_count": paginator.count,
            "next_page": page.next_page_number() if page.has_next() else None,
        }

    if not form.has_changed() and request.GET.get("page") in (None, "", "1"):
        # What most visitors see, the same for all of them (events.search).
        page = cached(EVENT_LIST_FIRST_PAGE_KEY, lambda: fetch_page(1), EVENT_LIST_CACHE_TIMEOUT)
    else:
        page = fetch_page(request.GET.get("page"))

    next_page_url = None
    if page["next_page"]:
        next_params = request.GET.copy()
        next_params["page"] = page["next_page"]
        next_page_url = f"{request.path}?{next_params.urlencode()}"

    context = {
        "form": form,
        "events": page["events"],
        "total_count": page["total_count"],
        "next_page_url": next_page_url,
        "active_filters": form.active_filters(request.path),
        # Pinned above the date-ordered list (content.Promotion), on the
        # unfiltered list only: a search shows just what was asked for.
        "promotions": [] if form.has_changed() else promotions_showing(Promotion.EVENT_LIST_TOP),
    }
    # Infinite scroll (htmx "revealed" trigger, see _event_results_page.html):
    # subsequent pages return just the new date-group fragment, not the full page.
    if request.headers.get("HX-Request") == "true":
        return render(request, "events/partials/_event_results_page.html", context)
    return render(request, "events/event_list.html", context)


def upcoming_sessions_widget(request):
    """Lazy-loaded batches for the home page's "Upcoming sessions" carousel.

    Returns just the next batch of cards (see _upcoming_sessions_page.html),
    triggered by htmx as the carousel is scrolled — same paging approach as
    event_list's infinite scroll, but with an `intersect root:...` trigger
    instead of `revealed` since this list scrolls horizontally inside its
    own container rather than the window.
    """
    paginator = Paginator(upcoming_available_events(), WIDGET_PAGE_SIZE)
    page = paginator.get_page(request.GET.get("page"))

    next_page_url = None
    if page.has_next():
        next_page_url = f"{reverse('upcoming_sessions_widget')}?page={page.next_page_number()}"

    return render(
        request,
        "events/partials/_upcoming_sessions_page.html",
        {
            "events": page.object_list,
            "next_page_url": next_page_url,
        },
    )


def event_detail(request, event_id):
    event = get_object_or_404(Event.objects.visible().with_confirmed_count(), id=event_id)
    faqs = FAQ.objects.for_event(event)

    all_registered = False
    if request.user.is_authenticated:
        children = list(Ninja.objects.signable_by(request.user))
        if children:
            registered_count = Registration.objects.filter(event=event, ninja__in=children).count()
            all_registered = registered_count == len(children)

    return render(
        request,
        "events/event_detail.html",
        {
            "event": event,
            "faqs": faqs,
            "all_registered": all_registered,
            "public_team": session_team.public_team(event),
            "helper": _helper_context(request.user, event),
        },
    )


def _helper_context(user, event):
    """For a champion or mentor of the session's dojo (`managing_membership`:
    active, valid background check): their place on its team, for the
    "Help at this session" card. None for everyone else."""
    membership = managing_membership(user, event.dojo)
    if membership is None:
        return None
    return {
        "on_team": event.team.filter(pk=membership.pk).exists(),
        "invitation": session_team.open_invitation(event, membership),
        "can_change": session_team.takes_invitations(event),
    }


@login_required
def event_team_help(request, event_id, action):
    """A champion or mentor puts themselves on the session's team, takes
    themselves off, or answers their invitation, from its public page (POST;
    events.session_team.act_for_self). A 404 for anyone else."""
    event = get_object_or_404(Event.objects.visible(), id=event_id)
    membership = managing_membership(request.user, event.dojo)
    if membership is None or action not in session_team.SELF_ACTIONS:
        raise Http404
    if request.method == "POST":
        try:
            if session_team.act_for_self(event, membership, request.user, action):
                messages.success(request, HELP_MESSAGES[action])
        except session_team.TeamError as problem:
            messages.error(request, str(problem))
    return redirect(reverse("event_detail", kwargs={"event_id": event.pk}) + "#help")


HELP_MESSAGES = {
    "join": gettext_lazy("Thanks! You're on this session's team."),
    "accept": gettext_lazy("Thanks! You're on this session's team."),
    "leave": gettext_lazy("You're off this session's team."),
    "decline": gettext_lazy("Thanks for letting the team know."),
}


def _registrations_of(event, account):
    """{ninja_id: Registration} for the children `account` may sign up."""
    return {
        r.ninja_id: r for r in Registration.objects.filter(event=event, ninja__in=Ninja.objects.signable_by(account))
    }


@login_required
def event_signup(request, event_id):
    event = get_object_or_404(Event.objects.visible(), id=event_id)
    if event.registers_externally:
        # Registrations happen elsewhere; its page links there.
        return redirect("event_detail", event_id=event.id)
    # An adult account signs up its own ninjas; a ninja's own login signs up
    # itself (Ninja.objects.signable_by).
    guardian = request.user
    results = error = form = None
    ticked = []
    # The session's yes/no questions (events.questions), answered per child.
    questions = list(event.questions.all())
    if request.method == "POST":
        form = SignUpForm(request.POST, children=Ninja.objects.signable_by(guardian), questions=questions)
        results, error, questions = _sign_up(event, form, questions)

    # Read after a sign-up, so the children just signed up show as such
    # (e.g. back on this form through the browser's back button).
    existing_registrations = _registrations_of(event, guardian)
    if error:
        # Shown again: the children still to sign up stay ticked, in the
        # order they were ticked (who gets a place, who waits).
        ticked = [int(cid) for cid in form.ticked_ids() if int(cid) not in existing_registrations]
    children = [
        {
            "child": child,
            "registration": existing_registrations.get(child.id),
            "questions": _question_fields(questions, child, form if error else None),
        }
        for child in Ninja.objects.signable_by(guardian)
    ]
    return render(
        request,
        "events/event_signup.html",
        {
            "event": event,
            "full": event.places_left <= 0,
            "closed": not event.registration_open,
            "guardian": guardian,
            "children": children,
            "all_registered": bool(children) and all(entry["registration"] for entry in children),
            "results": results,
            "any_waitlisted": bool(results) and any(r["waiting_list"] for r in results),
            "error": error,
            "ticked": ticked,
            "has_questions": bool(questions),
        },
    )


def _sign_up(event, form, questions):
    """The posted sign-up: (results, error, questions). Places, positions and
    "already signed up" are decided under the session's lock
    (events.registrations), not from what the page read; the questions come
    back as they are now when they changed meanwhile."""
    if not event.registration_open:
        error = (
            _("Registrations for this session haven't opened yet.")
            if event.registration_not_yet_open
            else _("Registrations for this session are closed.")
        )
        return None, error, questions
    if not form.is_valid():
        return None, form.non_field_errors()[0], questions
    try:
        results = registrations.sign_up(event, form.cleaned_data["selected"], answers=form.cleaned_data["answers"])
    except registrations.RegistrationError as problem:
        if isinstance(problem, registrations.QuestionsChanged):
            questions = list(event.questions.all())
        return None, str(problem), questions
    given = form.cleaned_data["answers"]
    for result in results if questions else []:
        child_answers = given.get(result["child"].id, {})
        result["answers"] = [(q, child_answers[q.id]) for q in questions if q.id in child_answers]
    return results, None, questions


def _question_fields(questions, child, form):
    """One child's questions on the sign-up page: [{"question", "name",
    "value" ("yes", "no" or ""), "error"}]. Shown again after an error with
    the answers given and the missing ones marked."""
    return [
        {
            "question": question,
            "name": SignUpForm.answer_name(child.id, question.id),
            "value": form.posted_answer(child.id, question.id) if form is not None else "",
            "error": form is not None and (child.id, question.id) in form.question_errors,
        }
        for question in questions
    ]


@login_required
def team_invitation(request, invitation_id):
    """The invited person's answer to an invitation to run a session (the
    link in its mail; events.session_team): the session, who invited them,
    and *I'll be there* / *I can't* while it's open (POST `answer`). A 404
    for anyone else, so the link gives nothing away."""
    invitation = get_object_or_404(TeamInvitation, pk=invitation_id, membership__user=request.user)
    if request.method == "POST":
        answer = request.POST.get("answer")
        if answer not in ("accept", "decline"):
            raise Http404
        try:
            getattr(session_team, answer)(invitation, request.user)
        except session_team.TeamError as problem:
            messages.error(request, str(problem))
        else:
            if answer == "accept":
                messages.success(request, _("Thanks! You're on the session's team."))
            else:
                messages.success(request, _("Thanks for letting the team know."))
        return redirect("team_invitation", invitation_id=invitation.pk)
    event = invitation.event
    manages = invitation.membership.role in DojoMembership.MANAGER_ROLES and dojo_role(request.user, event.dojo)
    return render(
        request,
        "events/team_invitation.html",
        {
            "invitation": invitation,
            "event": event,
            "on_team": event.team.filter(pk=invitation.membership_id).exists(),
            "session_admin_url": reverse("dojo_event_detail", kwargs={"dojo_id": event.dojo_id, "event_id": event.pk})
            if manages
            else "",
        },
    )
