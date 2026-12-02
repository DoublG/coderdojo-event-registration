"""A session's Registrations page: who has a place and who is on the
waiting list, removing one for the family (they phoned or mailed the dojo)
and giving a free place to a child on the waiting list. Every champion or
mentor sees the list; changing it takes MANAGE_REGISTRATIONS and always goes
through events.registrations (cancel, give_place), so a freed place follows
the session's waiting-list mode (Event.waitlist_mode, the dojo's by default)
as when a family cancels:
the child waiting longest moves up, or, when the team chooses, it stays free
until someone presses Give a place here."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.models import Guardianship
from core.audit import log_access
from events import export, registrations
from events.models import Event, Registration

from ..access import MANAGE_EVENTS, MANAGE_REGISTRATIONS, require_dojo_access
from ..forms import RemoveRegistrationForm
from .common import _admin_context


def _can_change(event):
    """Places stay as they are once a session has ended: they're the
    record of who came (attendance, badges, engagement)."""
    return event.end_time > timezone.now()


def _list_redirect(event):
    return redirect("dojo_event_registrations", dojo_id=event.dojo_id, event_id=event.id)


def _session_registrations(event):
    return list(
        Registration.objects.filter(event=event)
        .select_related("ninja")
        .prefetch_related(
            Prefetch(
                "ninja__guardianships",
                queryset=Guardianship.objects.select_related("guardian").order_by("created_at"),
            )
        )
    )


@login_required
def dojo_event_registrations(request, dojo_id, event_id):
    """Every child signed up for the session: the places (alphabetical) and
    the waiting list (in its order), with their guardians' names, so the
    team finds the right child when a family calls."""
    access = require_dojo_access(request, dojo_id)
    event = get_object_or_404(Event, id=event_id, dojo=access.dojo)
    rows = _session_registrations(event)
    places = sorted(
        (r for r in rows if not r.waiting_list), key=lambda r: (r.ninja.name.lower(), r.ninja.family_name.lower())
    )
    waiting = sorted((r for r in rows if r.waiting_list), key=lambda r: r.position)
    can_change = _can_change(event) and access.can(MANAGE_REGISTRATIONS)
    return render(
        request,
        "dojos/dojo_event_registrations.html",
        {
            "event": event,
            "places": places,
            "waiting": waiting,
            "can_remove": can_change,
            # Give a place: a place free and children waiting (any mode; the
            # only way to fill it when the team chooses).
            "free_places": max(0, event.places - len(places)),
            "can_give": can_change and not event.registers_externally,
            "manual": event.team_chooses_places,
            "ended": not _can_change(event),
            "active": "events",
            **_admin_context(request, access),
        },
    )


@login_required
def dojo_event_registration_remove(request, dojo_id, event_id, registration_id):
    """GET asks; POST removes the place (or waiting-list spot) through
    events.registrations.cancel and, if ticked, mails the family. A place
    removed already goes back to the list."""
    access = require_dojo_access(request, dojo_id, MANAGE_REGISTRATIONS)
    event = get_object_or_404(Event, id=event_id, dojo=access.dojo)
    list_url = _list_redirect(event)
    registration = Registration.objects.filter(id=registration_id, event=event).select_related("ninja").first()
    if registration is None:
        messages.info(request, _("That registration was already removed."))
        return list_url
    if not _can_change(event):
        messages.error(request, _("This session has ended, so its registrations stay as they are."))
        return list_url

    if request.method == "POST":
        form = RemoveRegistrationForm(request.POST)
        if form.is_valid():
            name = registration.ninja.full_name
            was_waiting = registration.waiting_list
            promoted = registrations.cancel(
                registration, cancelled_by=request.user, tell_family=form.cleaned_data["tell_family"]
            )
            if was_waiting:
                text = _("%(name)s is off the waiting list.") % {"name": name}
            else:
                text = _("%(name)s's place is cancelled.") % {"name": name}
            if promoted:
                text += " " + _("%(name)s moved up from the waiting list; their family got a mail.") % {
                    "name": promoted.ninja.full_name
                }
            elif not was_waiting and event.registration_set.filter(waiting_list=True).exists():
                # The team chooses (Event.waitlist_mode): the place stays free.
                text += " " + _("The place is free: give it to a child on the waiting list.")
            messages.success(request, text)
            return list_url
    else:
        form = RemoveRegistrationForm()

    return render(
        request,
        "dojos/dojo_event_registration_remove.html",
        {
            "event": event,
            "registration": registration,
            "manual": event.team_chooses_places,
            "form": form,
            "active": "events",
            **_admin_context(request, access),
        },
    )


@login_required
def dojo_event_give_place(request, dojo_id, event_id, registration_id):
    """POST only: give a child on the waiting list a free place
    (events.registrations.give_place, which mails the family), whatever
    their position. The way a dojo whose team chooses fills a freed place;
    a dojo in automatic mode can use it too."""
    access = require_dojo_access(request, dojo_id, MANAGE_REGISTRATIONS)
    event = get_object_or_404(Event, id=event_id, dojo=access.dojo)
    if request.method == "POST":
        registration = get_object_or_404(event.registration_set.select_related("ninja"), id=registration_id)
        if not _can_change(event):
            messages.error(request, _("This session has ended, so its registrations stay as they are."))
            return _list_redirect(event)
        try:
            registrations.give_place(registration)
        except registrations.RegistrationError as problem:
            messages.error(request, str(problem))
        else:
            messages.success(
                request,
                _("%(child)s now has a place, and the family is mailed.") % {"child": registration.ninja.full_name},
            )
    return _list_redirect(event)


@login_required
def dojo_event_registrations_csv(request, dojo_id, event_id):
    """The session's registrations as a CSV file (events.export). Anyone who
    manages the dojo's sessions; each download is recorded in the audit log,
    since it hands out a list of children."""
    access = require_dojo_access(request, dojo_id, MANAGE_EVENTS)
    event = get_object_or_404(Event, id=event_id, dojo=access.dojo, external_registration_url="")
    log_access(event)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="registrations-{event.start_time:%Y-%m-%d}-{event.id}.csv"'
    )
    export.write_csv(event, response)
    return response
