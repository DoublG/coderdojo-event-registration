"""Signing children up for a session, cancelling a place and filling the
places the team added: the places, the waiting list and its positions (CAPACITY.md, finding 1).

Both lock the session's row first (`SELECT ... FOR UPDATE`), so sign-ups
and cancellations for one session happen one at a time: two families
clicking at the same moment can't both take the last place, get the same
waiting-list position, or be promoted into the same freed place. Everything
they decide on (who's already signed up, how many places are taken, whether
registrations are still open) is read after taking the lock. Django runs
MySQL at READ COMMITTED, so those reads see what the transaction before
committed. Sessions don't wait on each other: the lock is per session."""

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Max
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts.home_dojo import assign_on_signup
from dojos.team import notify_managers
from mailing.automated import booking_mail, place_removed_mail, waitlist_promoted_mail

from . import questions as event_questions
from .models import Event, Registration, RegistrationCancellation

if TYPE_CHECKING:  # types only
    from accounts.models import Ninja, User


class RegistrationError(Exception):
    """A sign-up that can't happen, with a message for the family."""


class QuestionsChanged(RegistrationError):
    """The session's questions changed while the sign-up form was open (or
    an answer is missing): the family checks them again."""


def _lock(event_id: int) -> Event:
    return Event.objects.select_for_update().get(pk=event_id)


def sign_up(
    event: Event,
    children: "Sequence[Ninja]",
    answers: Mapping[int, Mapping[int, bool]] | None = None,
) -> list[dict[str, Any]]:
    """Sign `children` up for `event`, in order: a confirmed place while
    there are places, the waiting list after that. Children already signed
    up are skipped. Returns [{"child", "waiting_list", "registration"}] for
    the new ones; raises RegistrationError when registrations are closed or every
    child is already signed up. Their booking mail is queued in the same
    transaction: none for a sign-up that didn't happen.

    `answers` is {child_id: {question_id: bool}} for the session's yes/no
    questions (events.questions): every new child answers every question
    as they stand under the lock, or nothing is saved (QuestionsChanged)."""
    with transaction.atomic():
        event = _lock(event.pk)
        if not event.registration_open:
            if event.registration_not_yet_open:
                raise RegistrationError(_("Registrations for this session haven't opened yet."))
            raise RegistrationError(_("Registrations for this session are closed."))
        signed_up = set(
            Registration.objects.filter(event=event, ninja__in=children).values_list("ninja_id", flat=True)
        )
        new_children = [child for child in children if child.id not in signed_up]
        if not new_children:
            raise RegistrationError(_("The child(ren) you selected are already signed up for this session."))

        questions = list(event.questions.all())
        if event_questions.missing_answers(questions, new_children, answers or {}):
            raise QuestionsChanged(_("The questions for this session changed, please check them again."))

        position = Registration.objects.filter(event=event).aggregate(Max("position"))["position__max"] or 0
        confirmed = Registration.objects.filter(event=event, waiting_list=False).count()
        pathways = list(event.pathways.all())
        results: list[dict[str, Any]] = []
        for child in new_children:
            position += 1
            waiting_list = confirmed >= event.places
            registration = Registration.objects.create(
                event=event, ninja=child, waiting_list=waiting_list, position=position
            )
            # What the ninja works on starts as everything the session
            # covers; the dojo team narrows it on the attendance list.
            registration.pathways.set(pathways)
            if questions:
                event_questions.save_answers(registration, questions, (answers or {})[child.pk])
            # A child's first sign-up gives them their home dojo.
            assign_on_signup(child, event.dojo)
            if not waiting_list:
                confirmed += 1
            results.append({"child": child, "waiting_list": waiting_list, "registration": registration})
            booking_mail(registration)
        return results


def cancel(registration: Registration, cancelled_by: "User | None", tell_family: bool = False) -> Registration | None:
    """Cancel `registration` (logged as a RegistrationCancellation). When it
    held a confirmed place and the session now has a place free, the child
    waiting longest gets it and their family is mailed. Returns the promoted
    registration, or None. A registration cancelled already (a second click)
    does nothing. In a session whose team chooses (Event.waitlist_mode) the place
    stays free and the team is told instead (give_place).

    `tell_family` is for the dojo team removing a place on the family's
    behalf (they phoned or mailed): the family gets `place_removed`, queued
    in the same transaction."""
    with transaction.atomic():
        event = _lock(registration.event_id)
        current = Registration.objects.filter(pk=registration.pk).select_related("ninja", "event__dojo").first()
        if current is None:
            return None
        registration = current
        if tell_family:
            # Before the delete: the mail's idempotency key is the registration's id.
            place_removed_mail(registration)
        RegistrationCancellation.objects.create(
            ninja=registration.ninja,
            event=event,
            was_waitlisted=registration.waiting_list,
            signed_up_at=registration.created_at,
            cancelled_by=cancelled_by,
        )
        was_confirmed = not registration.waiting_list
        registration.delete()
        if not was_confirmed:
            return None
        promoted = _promote(event, at_most=1)
        if not promoted and event.team_chooses_places:
            _tell_team_a_place_is_free(event, cancelled_by)
        return promoted[0] if promoted else None


def _tell_team_a_place_is_free(event: Event, cancelled_by: "User | None") -> None:
    """In "The team chooses" mode nobody moves up by itself: the dojo's
    managers are told a place is free while children are waiting (not the
    one who removed the place themselves on the Registrations page)."""
    waiting = Registration.objects.filter(event=event, waiting_list=True).count()
    if waiting:
        notify_managers(
            event.dojo,
            gettext_lazy(
                "A place is free at %(event)s, with %(count)s on the waiting list: give it on the session's "
                "Registrations page."
            ),
            url=reverse("dojo_event_registrations", args=[event.dojo_id, event.pk]),
            exclude=cancelled_by,
            params={"event": event.name, "count": waiting},
            once_unread=True,
        )


def fill_free_places(event: Event) -> list[Registration]:
    """Give the session's free places to the children waiting longest, in
    waiting-list order, and mail each family (DATA_MODEL_NOTICES.md, "Related
    fix"). Called after the team raised the places (the event form, the
    API's sync); does nothing for a session that has started or is cancelled.
    Returns the promoted registrations."""
    with transaction.atomic():
        event = _lock(event.pk)
        if event.start_time <= timezone.now() or event.status == Event.CANCELLED:
            return []
        return _promote(event)


def give_place(registration: Registration) -> Registration:
    """The dojo team gives a waiting child a free place (whatever the dojo's
    waiting-list mode: the only way to fill a place in "The team chooses"
    mode). Under the session's lock; raises RegistrationError when the child
    isn't waiting any more or no place is free. Mails the family."""
    with transaction.atomic():
        event = _lock(registration.event_id)
        current = Registration.objects.select_related("ninja").filter(pk=registration.pk).first()
        if current is None or not current.waiting_list:
            raise RegistrationError(_("This child isn't on the waiting list any more."))
        if event.places - Registration.objects.filter(event=event, waiting_list=False).count() <= 0:
            raise RegistrationError(_("No place is free."))
        current.waiting_list = False
        current.save(update_fields=["waiting_list"])
        waitlist_promoted_mail(current)
        return current


def add_by_team(event: Event, ninja: "Ninja") -> Registration:
    """The dojo team puts a child of its own dojo (home dojo = the session's
    dojo) on the session's attendance list, e.g. one who came without
    signing up. A confirmed place even when the session is full: the team
    decides, the child is there. A child on the waiting list gets a place
    (and the family the promotion mail while the session hasn't started); a
    new child gets no mail: the family didn't book it. Under the session's
    lock; raises RegistrationError for a child with a place already, one of
    another dojo, a cancelled session or one that registers elsewhere. The
    audit log records who did it (Registration is recorded)."""
    with transaction.atomic():
        event = _lock(event.pk)
        if event.status == Event.CANCELLED:
            raise RegistrationError(_("This session is cancelled."))
        if event.registers_externally:
            raise RegistrationError(_("This session's sign-ups are on another website."))
        if ninja.home_dojo_id != event.dojo_id:
            raise RegistrationError(_("Only children whose home dojo is this dojo can be added here."))
        current = Registration.objects.filter(event=event, ninja=ninja).first()
        if current is not None:
            if not current.waiting_list:
                raise RegistrationError(_("%(name)s already has a place at this session.") % {"name": ninja.full_name})
            current.waiting_list = False
            current.save(update_fields=["waiting_list"])
            if event.start_time > timezone.now():
                waitlist_promoted_mail(current)
            return current
        position = Registration.objects.filter(event=event).aggregate(Max("position"))["position__max"] or 0
        registration = Registration.objects.create(event=event, ninja=ninja, waiting_list=False, position=position + 1)
        registration.pathways.set(event.pathways.all())
        return registration


def _promote(event: Event, at_most: int | None = None) -> list[Registration]:
    """Under the session's lock: move waiting children into the places that
    are really free (a session the team gave fewer places after it filled up
    stays as it is), at most `at_most` of them. Nothing in a session whose
    team chooses who gets a free place (`Event.waitlist_mode`, `give_place`)."""
    if event.team_chooses_places:
        return []
    free = event.places - Registration.objects.filter(event=event, waiting_list=False).count()
    if at_most is not None:
        free = min(free, at_most)
    if free <= 0:
        return []
    promoted = list(Registration.objects.filter(event=event, waiting_list=True).order_by("position")[:free])
    for registration in promoted:
        registration.waiting_list = False
        registration.save(update_fields=["waiting_list"])
        waitlist_promoted_mail(registration)
    return promoted
