import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from unittest.mock import patch

from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.templatetags.static import static
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import Ninja, User
from accounts.template_avatars import TEMPLATE_KID_AVATARS
from content.models import OrganisationTeamMember
from core.image_library import use_library_image
from core.testing import TempMediaMixin
from events.models import Event, Registration
from geo.models import AdministrativeBoundary, Municipality
from notifications.consumers import NotificationConsumer
from notifications.services import notify
from pathways.models import Pathway

from . import access, public_cache, team
from .models import Dojo, DojoMembership
from .testing import add_member, make_champion, make_dojo, make_mentor

IN_MEMORY_CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}


class DojoListViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_dojo("Ghent", location=Point(3.7174, 51.0543, srid=4326))
        make_dojo("Antwerp", location=Point(4.4025, 51.2194, srid=4326))

    def setUp(self):
        # The default-origin search result is cached (dojos/search.py) — the
        # test DB resets between tests/classes, the cache doesn't.
        cache.clear()

    def test_default_search_orders_by_distance_from_ghent(self):
        """No search submitted yet — falls back to the default (Ghent)
        origin, so results are still ordered nearest-first."""
        response = self.client.get(reverse("dojo_list"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/dojo_list.html")
        names = [dojo.name for dojo in response.context["dojos"]]
        self.assertEqual(names, ["Ghent", "Antwerp"])

    def test_the_search_form_has_labels_and_a_search_button(self):
        """The shared search form (.cd-search, like Events'): every field has a
        visible label, and the filters can be applied with a Search button,
        not only by pressing Enter in the location field."""
        response = self.client.get(reverse("dojo_list"))
        for field in ("dojo-location", "dojo-language", "dojo-pathway"):
            self.assertContains(response, f'for="{field}"')
        self.assertContains(response, 'class="cd-card cd-search"')
        self.assertContains(response, '<button type="submit" class="cd-btn cd-btn--secondary label">')

    def test_htmx_request_returns_partial_template(self):
        response = self.client.get(reverse("dojo_list"), HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/partials/_dojo_results_page.html")

    def test_filters_by_pathway(self):
        scratch = Pathway.objects.create(name="Scratch")
        python = Pathway.objects.create(name="Python")
        Dojo.objects.get(name="Ghent").pathways.set([python])
        Dojo.objects.get(name="Antwerp").pathways.set([scratch, python])
        self.client.get(reverse("dojo_list"))  # fills the cached unfiltered list

        response = self.client.get(reverse("dojo_list"), {"pathway": scratch.id})

        self.assertEqual([dojo.name for dojo in response.context["dojos"]], ["Antwerp"])
        self.assertEqual(response.context["total_count"], 1)
        self.assertContains(response, f'<option value="{scratch.id}" selected>Scratch</option>', html=True)

    def test_pathway_filter_lists_each_dojo_once_nearest_first(self):
        python = Pathway.objects.create(name="Python")
        scratch = Pathway.objects.create(name="Scratch")
        for dojo in Dojo.objects.all():
            dojo.pathways.set([python, scratch])

        response = self.client.get(reverse("dojo_list"), {"pathway": python.id})

        self.assertEqual([dojo.name for dojo in response.context["dojos"]], ["Ghent", "Antwerp"])

    def test_unknown_pathway_shows_every_dojo(self):
        response = self.client.get(reverse("dojo_list"), {"pathway": "999999"})

        self.assertEqual([dojo.name for dojo in response.context["dojos"]], ["Ghent", "Antwerp"])

    @patch("dojos.search.geocode")
    def test_typed_location_uses_geocoded_origin(self, mock_geocode):
        mock_geocode.return_value = (51.2194, 4.4025)  # Antwerp
        response = self.client.get(reverse("dojo_list"), {"location": "Antwerp"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["geocode_failed"])
        names = [dojo.name for dojo in response.context["dojos"]]
        self.assertEqual(names[0], "Antwerp")

    @patch("dojos.search.geocode")
    def test_failed_geocode_sets_flag_and_unordered_results(self, mock_geocode):
        mock_geocode.return_value = None
        response = self.client.get(reverse("dojo_list"), {"location": "Nowhereville"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["geocode_failed"])

    def test_no_filter_chips_without_a_search(self):
        response = self.client.get(reverse("dojo_list"))
        self.assertEqual(response.context["active_filters"], [])
        self.assertNotContains(response, "Filtered by:")

    @patch("dojos.search.geocode", return_value=(51.2194, 4.4025))
    def test_every_applied_filter_gets_a_chip_that_removes_only_it(self, _geocode):
        python = Pathway.objects.create(name="Python")
        response = self.client.get(
            reverse("dojo_list"),
            {
                "location": "Antwerp",
                "lat": "51.0",
                "lon": "3.7",
                "language": "nl-be",
                "pathway": python.id,
                "page": "2",
            },
        )
        chips = {chip.label: chip for chip in response.context["active_filters"]}
        self.assertEqual(list(chips), ["Location", "Language", "Pathway"])
        self.assertEqual(chips["Location"].value, "Antwerp")
        self.assertEqual(chips["Pathway"].value, "Python")
        path = reverse("dojo_list")
        # Dropping the location drops the "Use my location" coordinates too; every link starts on page 1.
        self.assertEqual(chips["Location"].remove_url, f"{path}?language=nl-be&pathway={python.id}")
        self.assertEqual(chips["Language"].remove_url, f"{path}?location=Antwerp&lat=51.0&lon=3.7&pathway={python.id}")
        self.assertContains(response, "<strong>Python</strong>", html=True)
        self.assertContains(
            response, f'<a class="cd-active-filters__clear body-sm" href="{path}">Clear all</a>', html=True
        )

    def test_use_my_location_shows_as_a_location_chip(self):
        response = self.client.get(reverse("dojo_list"), {"lat": "51.0", "lon": "3.7"})
        [chip] = response.context["active_filters"]
        self.assertEqual(
            (chip.label, chip.value, chip.remove_url), ("Location", "Your location", reverse("dojo_list"))
        )
        # One filter: nothing else to clear.
        self.assertNotContains(response, "Clear all")


class PostcodeSearchOriginTests(TestCase):
    """A logged-in account with a postcode (User.postal_code) starts the dojo
    finder there instead of Ghent; a search or "use my location" still wins."""

    @classmethod
    def setUpTestData(cls):
        make_dojo("Ghent", location=Point(3.7174, 51.0543, srid=4326))
        make_dojo("Hasselt", location=Point(5.3378, 50.9307, srid=4326))
        Municipality.objects.create(postal_code="3500", name="Hasselt", center=Point(5.3378, 50.9307, srid=4326))
        Municipality.objects.create(
            postal_code="3500", name="Sint-Lambrechts-Herk", center=Point(5.29, 50.94, srid=4326)
        )
        cls.limburger = User.objects.create(username="limburg", postal_code="3500")

    def setUp(self):
        cache.clear()

    def _names(self, response):
        return [dojo.name for dojo in response.context["dojos"]]

    def test_logged_in_account_with_a_postcode_starts_there(self):
        self.client.force_login(self.limburger)
        response = self.client.get(reverse("dojo_list"))
        self.assertEqual(self._names(response), ["Hasselt", "Ghent"])
        self.assertEqual(response.context["search_label"], "3500 Hasselt")

    def test_homepage_widget_uses_the_postcode_too(self):
        self.client.force_login(self.limburger)
        response = self.client.get(reverse("dojo_finder_widget"))
        self.assertEqual(self._names(response), ["Hasselt", "Ghent"])

    def test_without_a_postcode_or_login_it_is_still_ghent(self):
        self.assertEqual(self._names(self.client.get(reverse("dojo_list"))), ["Ghent", "Hasselt"])
        self.client.force_login(User.objects.create(username="no-postcode"))
        self.assertEqual(self._names(self.client.get(reverse("dojo_list"))), ["Ghent", "Hasselt"])

    def test_unknown_postcode_falls_back_to_ghent(self):
        self.client.force_login(User.objects.create(username="abroad", postal_code="9999"))
        self.assertEqual(self._names(self.client.get(reverse("dojo_list"))), ["Ghent", "Hasselt"])

    def test_postcode_default_is_not_cached_for_other_visitors(self):
        self.client.force_login(self.limburger)
        self.client.get(reverse("dojo_list"))
        self.client.logout()
        self.assertEqual(self._names(self.client.get(reverse("dojo_list"))), ["Ghent", "Hasselt"])

    @patch("dojos.search.geocode")
    def test_a_typed_search_still_wins(self, mock_geocode):
        mock_geocode.return_value = (51.0543, 3.7174)  # Ghent
        self.client.force_login(self.limburger)
        response = self.client.get(reverse("dojo_list"), {"location": "Gent"})
        self.assertEqual(self._names(response), ["Ghent", "Hasselt"])


class DojoFinderWidgetViewTests(TestCase):
    def test_renders_partial(self):
        cache.clear()  # see DojoListViewTests.setUp — same default-origin cache key
        make_dojo("Ghent", location=Point(3.7174, 51.0543, srid=4326))
        response = self.client.get(reverse("dojo_finder_widget"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/partials/_dojo_finder_widget_results.html")


class DojoDetailViewTests(TestCase):
    def test_existing_dojo_renders(self):
        dojo = make_dojo("Ghent")
        response = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": dojo.id}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["dojo"], dojo)

    def test_missing_dojo_is_404(self):
        response = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": 999999}))
        self.assertEqual(response.status_code, 404)

    def test_shows_every_session_on_the_soonest_date_with_one(self):
        dojo = make_dojo("Ghent")
        # 10:00 in two days: its other sessions stay on that day at any hour.
        day = timezone.localtime(timezone.now() + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        morning = Event.objects.create(
            name="Morning", dojo=dojo, status=Event.OPEN, places=10, start_time=day, end_time=day
        )
        afternoon = Event.objects.create(
            name="Afternoon",
            dojo=dojo,
            status=Event.OPEN,
            places=10,
            start_time=day + timedelta(hours=4),
            end_time=day + timedelta(hours=6),
        )
        later = Event.objects.create(
            name="Next week",
            dojo=dojo,
            status=Event.OPEN,
            places=10,
            start_time=day + timedelta(days=7),
            end_time=day + timedelta(days=7),
        )

        response = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": dojo.id}))

        self.assertEqual(list(response.context["next_events"]), [morning, afternoon])
        self.assertNotIn(later, response.context["next_events"])
        self.assertContains(response, "Morning")
        self.assertContains(response, "Afternoon")
        self.assertNotContains(response, "Next week")

    def test_no_upcoming_sessions_is_an_empty_list(self):
        dojo = make_dojo("Ghent")
        response = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": dojo.id}))
        self.assertEqual(response.context["next_events"], [])

    def test_sign_up_shortcut_only_shown_for_a_single_next_session(self):
        dojo = make_dojo("Ghent")
        # 10:00 in two days: its other sessions stay on that day at any hour.
        day = timezone.localtime(timezone.now() + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        event = Event.objects.create(
            name="Only session", dojo=dojo, status=Event.OPEN, places=10, start_time=day, end_time=day
        )
        url = reverse("dojo_detail", kwargs={"dojo_id": dojo.id})
        signup_url = reverse("event_signup", kwargs={"event_id": event.id})
        signup_link = f'<a class="cd-btn cd-btn--primary label" href="{signup_url}">Sign up now</a>'
        # One session: the hero shortcut plus the card's own button, both
        # pointing at it.
        self.assertContains(self.client.get(url), signup_link, count=2, html=True)

        Event.objects.create(
            name="Also that day",
            dojo=dojo,
            status=Event.OPEN,
            places=10,
            start_time=day + timedelta(hours=2),
            end_time=day + timedelta(hours=3),
        )
        # Two sessions that day: no single shortcut to pick one for, so only
        # the card's own per-session "Sign up now" button remains.
        self.assertContains(self.client.get(url), signup_link, count=1, html=True)


class DojoDetailCacheTests(TestCase):
    """dojos.public_cache: a dojo's page is cached, and shows a change to
    what it lists at once."""

    def setUp(self):
        cache.clear()
        self.champion = make_champion(username="champ", display_name="Champ")
        self.dojo = make_dojo("Ghent", champion=self.champion)
        self.url = reverse("dojo_detail", kwargs={"dojo_id": self.dojo.id})

    def _key(self):
        from .public_cache import KEY

        return KEY.format(dojo_id=self.dojo.id)

    def test_a_second_visit_reads_the_dojo_from_the_cache(self):
        self.client.get(self.url)
        self.assertIsNotNone(cache.get(self._key()))
        from core.testing import site_queries

        with site_queries() as captured:
            self.client.get(self.url)
        self.assertEqual(len(captured), 1, captured.queries)  # the next session, always live

    def test_a_new_update_and_a_new_team_member_show_at_once(self):
        from content.models import Announcement

        self.client.get(self.url)
        Announcement.objects.create(dojo=self.dojo, text="Laptops wanted", date=timezone.localdate())
        add_member(self.dojo, make_mentor(username="ment", display_name="Mentor Mo"))
        response = self.client.get(self.url)
        self.assertContains(response, "Laptops wanted")
        self.assertContains(response, "Mentor Mo")

    def test_a_team_members_profile_change_shows_but_a_login_keeps_the_cache(self):
        self.client.get(self.url)
        self.champion.last_login = timezone.now()
        self.champion.save(update_fields=["last_login"])
        self.assertIsNotNone(cache.get(self._key()))
        self.champion.title = "Robot whisperer"
        self.champion.save()
        self.assertContains(self.client.get(self.url), "Robot whisperer")

    def test_the_next_sessions_places_stay_live(self):
        start = timezone.now() + timedelta(days=2)
        event = Event.objects.create(
            name="Session", dojo=self.dojo, status=Event.OPEN, places=2, start_time=start, end_time=start
        )
        self.assertEqual(self.client.get(self.url).context["next_events"][0].places_left, 2)
        Registration.objects.create(
            event=event, ninja=Ninja.objects.create(name="Kid"), position=1, waiting_list=False
        )
        self.assertEqual(self.client.get(self.url).context["next_events"][0].places_left, 1)

    def test_a_dojo_going_dormant_is_gone_at_once(self):
        self.client.get(self.url)
        self.dojo.status = Dojo.DORMANT
        self.dojo.save()
        self.assertEqual(self.client.get(self.url).status_code, 404)


class DojoTeamViewTests(TestCase):
    def test_lists_champion_first_then_mentors_and_youth_mentors(self):
        owner = make_champion(username="owner1", first_name="Zoe")
        dojo = make_dojo("Ghent", champion=owner)
        # "Aaron" sorts before "Zoe" — the champion still comes first.
        add_member(dojo, make_mentor(username="m1", first_name="Aaron"))
        add_member(
            dojo,
            User.objects.create(username="kid", first_name="Kid", account_type=User.NINJA),
            DojoMembership.YOUTH_MENTOR,
        )

        response = self.client.get(reverse("dojo_team", kwargs={"dojo_id": dojo.id}))

        self.assertEqual(response.status_code, 200)
        roles = [m.role for m in response.context["mentors"]]
        self.assertEqual(roles, [DojoMembership.CHAMPION, DojoMembership.MENTOR, DojoMembership.YOUTH_MENTOR])
        self.assertEqual(response.context["mentors"][0].user_id, owner.pk)

    def test_hides_opted_out_requested_and_former_members(self):
        dojo = make_dojo("Ghent")
        add_member(dojo, make_mentor(username="shy", show_on_team_pages=False))
        add_member(dojo, make_mentor(username="asking"), status=DojoMembership.REQUESTED)
        add_member(dojo, make_mentor(username="gone"), status=DojoMembership.DORMANT)

        response = self.client.get(reverse("dojo_team", kwargs={"dojo_id": dojo.id}))

        self.assertEqual(list(response.context["mentors"]), [])

    def test_profile_is_shared_across_dojos(self):
        mentor = make_mentor(username="m1", first_name="Ann", last_name="Lee", title="Teacher")
        for name in ("Ghent", "Antwerp"):
            dojo = make_dojo(name)
            add_member(dojo, mentor)
            response = self.client.get(reverse("dojo_team", kwargs={"dojo_id": dojo.id}))
            self.assertContains(response, "Ann Lee")
            self.assertContains(response, "Teacher")


class YouthMentorAvatarTests(TempMediaMixin, TestCase):
    """A youth mentor's team-page avatar is the standard avatar the child
    picked (Ninja.photo), never another photo of the child (one set in
    the Django admin)."""

    def setUp(self):
        super().setUp()
        self.dojo = make_dojo("Ghent")
        self.kid = User.objects.create(username="kid", first_name="Kid", account_type=User.NINJA)
        self.ninja = Ninja.objects.create(name="Kid", account=self.kid)
        self.membership = add_member(self.dojo, self.kid, DojoMembership.YOUTH_MENTOR)
        self.url = reverse("dojo_team", kwargs={"dojo_id": self.dojo.id})

    def test_shows_the_childs_standard_avatar(self):
        use_library_image(self.ninja, "photo", "ninjas", TEMPLATE_KID_AVATARS[0][0], save=True)

        self.assertEqual(self.membership.photo, self.ninja.photo)
        self.assertContains(self.client.get(self.url), self.ninja.photo.url)

    def test_never_shows_an_uploaded_photo_of_the_child(self):
        self.ninja.photo = "ninjas/uploaded.jpg"
        self.ninja.save()

        self.assertFalse(DojoMembership.objects.get(pk=self.membership.pk).photo)
        self.assertNotContains(self.client.get(self.url), "uploaded.jpg")

    def test_the_accounts_own_team_photo_wins(self):
        use_library_image(self.ninja, "photo", "ninjas", TEMPLATE_KID_AVATARS[0][0], save=True)
        use_library_image(self.kid, "photo", "ninjas", TEMPLATE_KID_AVATARS[1][0], save=True)

        self.assertEqual(DojoMembership.objects.get(pk=self.membership.pk).photo, self.kid.photo)

    def test_a_new_avatar_clears_the_cached_dojo_page(self):
        public_cache.detail(self.dojo.id)
        use_library_image(self.ninja, "photo", "ninjas", TEMPLATE_KID_AVATARS[0][0], save=True)

        mentors = public_cache.detail(self.dojo.id)["mentors"]
        self.assertEqual(mentors[0].photo.name, self.ninja.photo.name)


class PublicDojoVisibilityTests(TestCase):
    """Only `active` dojos (and their events) are public — draft, dormant
    and archived ones are hidden from the finder and their own pages."""

    def test_non_active_dojo_pages_are_404(self):
        for status in (Dojo.DRAFT, Dojo.DORMANT, Dojo.ARCHIVED):
            with self.subTest(status=status):
                dojo = make_dojo(f"Dojo {status}", status=status)
                self.assertEqual(self.client.get(reverse("dojo_detail", kwargs={"dojo_id": dojo.id})).status_code, 404)
                self.assertEqual(self.client.get(reverse("dojo_team", kwargs={"dojo_id": dojo.id})).status_code, 404)

    def test_finder_lists_active_dojos_only(self):
        make_dojo("Live", location=Point(3.72, 51.05, srid=4326))
        make_dojo("Sleeping", status=Dojo.DORMANT, location=Point(3.72, 51.05, srid=4326))
        cache.clear()

        response = self.client.get(reverse("dojo_list"))

        self.assertEqual([d.name for d in response.context["dojos"]], ["Live"])

    def test_events_of_non_active_dojos_are_hidden(self):
        dojo = make_dojo("Sleeping", status=Dojo.DORMANT)
        event = Event.objects.create(
            name="Session",
            dojo=dojo,
            status=Event.OPEN,
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        self.assertFalse(Event.objects.visible().filter(id=event.id).exists())
        self.assertEqual(self.client.get(reverse("event_detail", kwargs={"event_id": event.id})).status_code, 404)

    def test_new_dojo_defaults_to_draft(self):
        self.assertEqual(Dojo.objects.create(name="New").status, Dojo.DRAFT)


class DojoMembershipRulesTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)

    def test_only_one_active_champion(self):
        other = DojoMembership(
            dojo=self.dojo,
            user=make_champion(username="owner2"),
            role=DojoMembership.CHAMPION,
            status=DojoMembership.ACTIVE,
        )
        with self.assertRaises(ValidationError):
            other.clean()

    def test_youth_mentor_must_be_a_ninja_account(self):
        adult = DojoMembership(
            dojo=self.dojo, user=User.objects.create(username="adult"), role=DojoMembership.YOUTH_MENTOR
        )
        with self.assertRaises(ValidationError):
            adult.clean()

    def test_ninja_account_can_only_be_youth_mentor(self):
        kid = DojoMembership(
            dojo=self.dojo,
            user=User.objects.create(username="kid", account_type=User.NINJA),
            role=DojoMembership.MENTOR,
        )
        with self.assertRaises(ValidationError):
            kid.clean()

    def test_youth_mentor_promoted_by_another_dojos_team_is_invalid(self):
        elsewhere = make_dojo("Antwerp", champion=make_champion(username="owner2"))
        kid = DojoMembership(
            dojo=self.dojo,
            user=User.objects.create(username="kid", account_type=User.NINJA),
            role=DojoMembership.YOUTH_MENTOR,
            promoted_by=elsewhere.champion_membership,
        )
        with self.assertRaises(ValidationError):
            kid.clean()

    def test_one_membership_per_account_per_dojo(self):
        with self.assertRaises(IntegrityError):
            add_member(self.dojo, self.owner)

    def test_former_member_stays_on_past_event_teams(self):
        mentor = add_member(self.dojo, make_mentor(username="m1"))
        event = Event.objects.create(
            name="Past",
            dojo=self.dojo,
            start_time="2020-01-01T10:00:00Z",
            end_time="2020-01-01T12:00:00Z",
            places=10,
        )
        event.team.add(mentor)

        team.leave(mentor)

        mentor.refresh_from_db()
        self.assertEqual(mentor.status, DojoMembership.DORMANT)
        self.assertEqual(list(event.team.all()), [mentor])
        self.assertEqual(mentor.sessions_run, 1)


class DojoAttendancePageTests(TestCase):
    """The sidebar's Attendance page: the list for the next session."""

    def test_dojo_with_no_sessions_still_renders(self):
        owner = make_champion(username="owner1")
        dojo = make_dojo("Ghent", champion=owner)
        self.client.force_login(owner)

        response = self.client.get(reverse("dojo_attendance", kwargs={"dojo_id": dojo.id}))

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["session"])

    def test_shows_real_registrations_for_next_session(self):
        owner = make_champion(username="owner1")
        dojo = make_dojo("Ghent", champion=owner)
        event = Event.objects.create(
            name="Session",
            dojo=dojo,
            status=Event.OPEN,
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        registration = Registration.objects.create(
            event=event,
            ninja=Ninja.objects.create(name="Mila"),
            waiting_list=False,
            position=1,
            attended=True,
        )
        self.client.force_login(owner)

        response = self.client.get(reverse("dojo_attendance", kwargs={"dojo_id": dojo.id}))

        self.assertEqual(response.context["session"], event)
        self.assertEqual(response.context["registrations"], [registration])
        self.assertContains(response, "Mila")
        self.assertContains(response, "1 of 1 present")

    def test_missing_dojo_is_404(self):
        owner = make_champion(username="owner1")
        self.client.force_login(owner)
        response = self.client.get(reverse("dojo_attendance", kwargs={"dojo_id": 999999}))
        self.assertEqual(response.status_code, 404)

    def test_anonymous_redirected_to_login(self):
        dojo = make_dojo("Ghent")
        response = self.client.get(reverse("dojo_attendance", kwargs={"dojo_id": dojo.id}))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_another_owner_gets_404(self):
        owner = make_champion(username="owner1")
        other_owner = make_champion(username="owner2")
        dojo = make_dojo("Ghent", champion=owner)
        self.client.force_login(other_owner)

        response = self.client.get(reverse("dojo_attendance", kwargs={"dojo_id": dojo.id}))

        self.assertEqual(response.status_code, 404)


class DojoDashboardTests(TestCase):
    """The dashboard's overview (dojos.dashboard): what needs the team, the
    next sessions, the dojo's ninjas and its year so far."""

    def setUp(self):
        self.owner = make_champion(username="owner1", first_name="Olga", last_name="Owner")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.mentor = make_mentor(username="mentor1", first_name="Hanna", last_name="Helper")
        self.mentor_membership = add_member(self.dojo, self.mentor)
        self.url = reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.id})

    def _event(self, days, status=Event.OPEN, places=10, name="Session"):
        start = timezone.now() + timedelta(days=days)
        return Event.objects.create(
            name=name,
            dojo=self.dojo,
            status=status,
            start_time=start,
            end_time=start + timedelta(hours=2),
            places=places,
        )

    def _register(self, event, name="Mila", waiting_list=False, attended=None, **ninja_fields):
        ninja = Ninja.objects.create(name=name, **ninja_fields)
        return Registration.objects.create(
            event=event, ninja=ninja, waiting_list=waiting_list, position=1, attended=attended
        )

    def _get(self, user):
        self.client.force_login(user)
        return self.client.get(self.url)

    def test_renders_with_nothing_yet(self):
        response = self._get(self.owner)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/dojo_dashboard.html")
        overview = response.context["overview"]
        self.assertIsNone(overview.next_session)
        self.assertEqual(overview.members, 0)
        self.assertContains(response, "No sessions planned.")

    def test_gating(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(make_champion(username="stranger"))
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_sidebar_links_the_dashboard_and_attendance(self):
        response = self._get(self.owner)
        self.assertContains(response, f'href="{self.url}" class="cd-admin-nav__link label cd-admin-nav__link--active"')
        self.assertContains(response, reverse("dojo_attendance", kwargs={"dojo_id": self.dojo.id}))

    def test_next_session_and_coming_up(self):
        later = self._event(20, name="Later")
        nxt = self._event(3, name="Next one", places=2)
        nxt.team.add(self.mentor_membership)
        self._register(nxt, "Mila")
        self._register(nxt, "Noah", waiting_list=True)
        overview = self._get(self.owner).context["overview"]
        self.assertEqual(overview.next_session, nxt)
        self.assertEqual(overview.next_session.confirmed_count, 1)
        self.assertEqual(overview.next_session_waiting, 1)
        self.assertEqual([[d.events for d in period.dates] for period in overview.agenda], [[[nxt]], [[later]]])
        self.assertTrue(overview.agenda[0].dates[0].selected)
        self.assertFalse(overview.agenda[1].dates[0].selected)
        response = self.client.get(self.url)
        self.assertContains(response, "1 of 2 places taken")
        self.assertContains(response, "Hanna Helper")
        self.assertContains(
            response, reverse("dojo_event_attendance", kwargs={"dojo_id": self.dojo.id, "event_id": nxt.id})
        )

    def test_agenda_periods(self):
        from datetime import date

        from dojos.dashboard import period_title

        wednesday = date(2026, 10, 14)
        self.assertEqual(period_title(wednesday, wednesday), "Today")
        self.assertEqual(period_title(date(2026, 10, 18), wednesday), "This week")
        self.assertEqual(period_title(date(2026, 10, 19), wednesday), "Next week")
        self.assertEqual(period_title(date(2026, 10, 25), wednesday), "Next week")
        self.assertEqual(period_title(date(2026, 10, 26), wednesday), "Later in October")
        self.assertEqual(period_title(date(2026, 11, 7), wednesday), "November")
        self.assertEqual(period_title(date(2027, 1, 9), wednesday), "January 2027")

    def test_agenda_groups_sessions_of_one_day(self):
        from dojos.dashboard import agenda

        start = timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=10), time(10)))
        morning = Event.objects.create(
            name="Morning",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=start,
            end_time=start + timedelta(hours=2),
            places=10,
        )
        afternoon = Event.objects.create(
            name="Afternoon",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=morning.start_time + timedelta(minutes=30),
            end_time=morning.end_time + timedelta(minutes=30),
            places=10,
        )
        [period] = agenda([morning, afternoon], timezone.localdate(morning.start_time))
        [day] = period.dates
        self.assertEqual(day.events, [morning, afternoon])
        self.assertTrue(day.selected)

    def test_next_session_shows_the_answers(self):
        from events.models import EventQuestion, RegistrationAnswer

        event = self._event(3)
        question = EventQuestion.objects.create(event=event, text="Own laptop?")
        RegistrationAnswer.objects.create(registration=self._register(event, "Mila"), question=question, answer=True)
        RegistrationAnswer.objects.create(registration=self._register(event, "Noah"), question=question, answer=False)
        response = self._get(self.owner)
        self.assertContains(response, "Own laptop?")
        self.assertContains(response, "1 yes · 1 no")

    def test_join_requests_only_for_who_manages_the_team(self):
        add_member(self.dojo, make_mentor(username="asker"), status=DojoMembership.REQUESTED)
        overview = self._get(self.owner).context["overview"]
        self.assertEqual(overview.attention.join_requests, 1)
        self.assertContains(self.client.get(self.url), "1 request to join the team is waiting.")

    def test_unmarked_attendance(self):
        past = self._event(-5, name="Past session")
        self._register(past, "Mila")
        self._register(past, "Noah", attended=True)
        self._register(past, "Zoe", waiting_list=True)
        marked = self._event(-12, name="All marked")
        self._register(marked, "Ann", attended=False)
        unmarked = self._get(self.owner).context["overview"].attention.unmarked_sessions
        self.assertEqual(unmarked, [past])
        self.assertEqual(unmarked[0].unmarked_count, 1)
        self.assertContains(self.client.get(self.url), "marked yet for 1 place")

    def test_drafts_and_sessions_without_a_team_soon(self):
        draft = self._event(5, status=Event.DRAFT, name="Draft soon")
        far = self._event(30, status=Event.DRAFT, name="Draft later")
        attention = self._get(self.owner).context["overview"].attention
        self.assertEqual(attention.drafts_soon, [draft])
        self.assertEqual(attention.without_team_soon, [draft])
        self.assertNotIn(far, attention.without_team_soon)
        self.assertFalse(attention.nothing_planned)

    def test_nothing_planned_in_the_next_six_weeks(self):
        self.assertTrue(self._get(self.owner).context["overview"].attention.nothing_planned)
        self._event(30)
        self.assertFalse(self.client.get(self.url).context["overview"].attention.nothing_planned)

    def test_champion_sees_every_expiring_check_mentor_only_their_own(self):
        self.mentor.background_check_expires_at = timezone.now() + timedelta(days=20)
        self.mentor.save()
        lapsed = make_mentor(username="lapsed", first_name="Lars", last_name="Lapsed")
        add_member(self.dojo, lapsed)
        lapsed.background_check_expires_at = timezone.now() - timedelta(days=1)
        lapsed.background_check_status = User.CHECK_SUBMITTED
        lapsed.save()

        checks = self._get(self.owner).context["overview"].attention.checks
        self.assertEqual({c.membership.user for c in checks}, {self.mentor, lapsed})
        response = self.client.get(self.url)
        self.assertContains(response, "Hanna Helper's background check ends on")
        self.assertContains(response, "Lars Lapsed's background check has ended")
        self.assertContains(response, "A new extract is being reviewed.")

        checks = self._get(self.mentor).context["overview"].attention.checks
        self.assertEqual([(c.membership.user, c.is_self) for c in checks], [(self.mentor, True)])
        self.assertContains(self.client.get(self.url), "Your background check ends on")

    def test_a_check_far_from_its_end_is_not_listed(self):
        self.assertEqual(self._get(self.owner).context["overview"].attention.checks, [])

    def test_ninjas_as_counts_per_stage(self):
        from events.models import NinjaEngagement

        for name, stage in (("Mila", "regular"), ("Noah", "regular"), ("Zoe", "at_risk")):
            ninja = Ninja.objects.create(name=name, home_dojo=self.dojo)
            NinjaEngagement.objects.create(
                ninja=ninja, dojo=self.dojo, main_dojo=self.dojo, stage=stage, computed_on=timezone.localdate()
            )
        Ninja.objects.create(name="Visitor")
        overview = self._get(self.owner).context["overview"]
        self.assertEqual(overview.members, 3)
        self.assertEqual([(s, n) for s, _label, n in overview.stages], [("regular", 2), ("at_risk", 1)])
        response = self.client.get(self.url)
        self.assertContains(response, "Regular: 2")
        self.assertNotContains(response, "Zoe")

    def test_this_year(self):
        from events.models import Belt, NinjaBelt

        past = self._event(-1)
        self._register(past, "Mila", attended=True)
        self._register(past, "Noah", attended=False)
        self._register(past, "Zoe")
        self._event(-2, status=Event.DRAFT)
        belt = Belt.objects.create(name="White", level=1)
        NinjaBelt.objects.create(
            ninja=past.registration_set.first().ninja,
            belt=belt,
            awarded_on=timezone.localdate(),
            awarded_as_membership=self.dojo.champion_membership,
        )
        year = self._get(self.owner).context["overview"].year
        if timezone.localtime(past.start_time).year == timezone.localtime().year:
            self.assertEqual((year.sessions, year.ninjas, year.turnout_percent, year.belts), (1, 1, 50, 1))

    def test_health_notes_never_show(self):
        event = self._event(3)
        self._register(event, "Mila", allergies_notes="Peanut allergy")
        self.assertNotContains(self._get(self.owner), "Peanut allergy")

    def test_reports_link_for_the_champion_only(self):
        reports = reverse("dojo_report_list", kwargs={"dojo_id": self.dojo.id})
        self.assertContains(self._get(self.owner), f'class="dash__link body-sm" href="{reports}"')
        self.assertNotContains(self._get(self.mentor), f'class="dash__link body-sm" href="{reports}"')


class DojoManageViewTests(TempMediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner, address="Oude Vismijn 3, Ghent")

    def _valid_post_data(self, **overrides):
        data = {
            "name": "CoderDojo Ghent",
            "tagline": "Build something awesome.",
            "description": "A friendly Saturday coding club.",
            "schedule_description": "Every 2nd Saturday",
            "min_age": "7",
            "max_age": "18",
            "email": "ghent@example.org",
            "phone": "+32 470 00 00 00",
            "municipality": "",
            "address": "Oude Vismijn 3, Ghent",
            "visit_notes": "Ring the bell at the side entrance.",
        }
        data.update(overrides)
        return data

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_another_owner_gets_404(self):
        other_owner = make_champion(username="owner2")
        self.client.force_login(other_owner)
        response = self.client.get(reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 404)

    def test_get_renders_form_prefilled_from_dojo(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].instance, self.dojo)

    def test_valid_post_updates_dojo_without_address_change(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}),
            self._valid_post_data(tagline="Updated tagline"),
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["saved"])
        self.dojo.refresh_from_db()
        self.assertEqual(self.dojo.tagline, "Updated tagline")

    @patch("dojos.views.profile.geocode")
    def test_address_change_geocodes_and_updates_province(self, mock_geocode):
        mock_geocode.return_value = (51.2194, 4.4025)  # Antwerp
        province = AdministrativeBoundary.objects.create(
            kind=AdministrativeBoundary.PROVINCE,
            name="Antwerp",
            boundary=MultiPolygon(Polygon(((4, 51), (4, 52), (5, 52), (5, 51), (4, 51)))),
        )
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}),
            self._valid_post_data(address="Some new address, Antwerp"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["geocode_failed"])
        self.dojo.refresh_from_db()
        self.assertAlmostEqual(self.dojo.location.y, 51.2194)
        self.assertAlmostEqual(self.dojo.location.x, 4.4025)
        self.assertEqual(self.dojo.province, province)

    @patch("dojos.views.profile.geocode")
    def test_failed_geocode_still_saves_other_fields(self, mock_geocode):
        mock_geocode.return_value = None
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}),
            self._valid_post_data(address="Nowhereville", tagline="Still saved"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["saved"])
        self.assertTrue(response.context["geocode_failed"])
        self.dojo.refresh_from_db()
        self.assertEqual(self.dojo.tagline, "Still saved")

    def test_unchanged_address_does_not_geocode(self):
        self.client.force_login(self.owner)
        with patch("dojos.views.profile.geocode") as mock_geocode:
            self.client.post(
                reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}),
                self._valid_post_data(),  # address unchanged from setUp
            )
        mock_geocode.assert_not_called()

    def test_template_icon_used_when_no_file_uploaded(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}),
            self._valid_post_data(template_icon="icon-02-robot.svg"),
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["saved"])
        self.dojo.refresh_from_db()
        self.assertEqual(self.dojo.icon.name, "library/dojos/icon-02-robot.svg")

    def test_template_icon_is_linked_not_copied(self):
        """Two dojos picking the same template icon share the one library
        file, and the edit form preselects it."""
        other = make_dojo("Antwerp", champion=make_champion(username="owner2"))
        self.client.force_login(self.owner)
        self.client.post(
            reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}),
            self._valid_post_data(template_icon="icon-02-robot.svg"),
        )
        self.client.force_login(other.champion)
        self.client.post(
            reverse("dojo_manage", kwargs={"dojo_id": other.id}),
            self._valid_post_data(name="CoderDojo Antwerp", template_icon="icon-02-robot.svg"),
        )

        other.refresh_from_db()
        self.assertEqual(other.icon.name, "library/dojos/icon-02-robot.svg")
        self.assertEqual(
            list((self.media_root / "library" / "dojos").iterdir()),
            [self.media_root / "library/dojos/icon-02-robot.svg"],
        )
        self.assertFalse((self.media_root / "dojos").exists())
        response = self.client.get(reverse("dojo_manage", kwargs={"dojo_id": other.id}))
        self.assertEqual(response.context["form"]["template_icon"].value(), "icon-02-robot.svg")

    def test_uploaded_icon_gets_its_own_copy(self):
        import io

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        png = io.BytesIO()
        Image.new("RGB", (4, 4)).save(png, "PNG")
        self.client.force_login(self.owner)
        upload = SimpleUploadedFile("mine.png", png.getvalue(), content_type="image/png")
        self.client.post(
            reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}),
            {**self._valid_post_data(template_icon="icon-02-robot.svg"), "icon": upload},
        )

        self.dojo.refresh_from_db()
        self.assertTrue(self.dojo.icon.name.startswith("dojos/"), self.dojo.icon.name)


class DojoEventListViewTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_another_owner_gets_404(self):
        other_owner = make_champion(username="owner2")
        self.client.force_login(other_owner)
        response = self.client.get(reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 404)

    def test_lists_events_including_drafts(self):
        """Unlike the public event list, the owner's own list must show
        every status — draft included — since this is where they'd publish
        one from."""
        draft = Event.objects.create(
            name="Draft session",
            dojo=self.dojo,
            status=Event.DRAFT,
            start_time="2030-01-01T10:00:00Z",
            end_time="2030-01-01T12:00:00Z",
            places=10,
        )
        self.client.force_login(self.owner)

        response = self.client.get(reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id}))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/dojo_event_list.html")
        self.assertEqual(list(response.context["events"]), [draft])


class DojoEventCreateViewTests(TempMediaMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)

    def _valid_post_data(self, **overrides):
        data = {
            "name": "Coding Saturday",
            "event_date": "01/01/2030",
            "start_time": "10:00",
            "end_time": "12:00",
            "places": "20",
            "venue_name": "",
            "template_image": "",
            "description": "",
            "min_age": "",
            "max_age": "",
            "team": [],
        }
        data.update(overrides)
        return data

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_another_owner_gets_404(self):
        other_owner = make_champion(username="owner2")
        self.client.force_login(other_owner)
        response = self.client.get(reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 404)

    def test_valid_post_creates_draft_event_and_redirects_to_list(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}), self._valid_post_data()
        )

        self.assertRedirects(response, reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id}))
        event = Event.objects.get(dojo=self.dojo)
        self.assertEqual(event.name, "Coding Saturday")
        self.assertEqual(event.status, Event.DRAFT)
        self.assertEqual(event.start_time.strftime("%d/%m/%Y %H:%M"), "01/01/2030 10:00")
        self.assertEqual(event.end_time.strftime("%d/%m/%Y %H:%M"), "01/01/2030 12:00")

    def test_audience_defaults_to_everyone_and_can_be_girls(self):
        self.client.force_login(self.owner)
        url = reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id})
        self.client.post(url, self._valid_post_data(name="A"))
        self.client.post(url, self._valid_post_data(name="B", event_date="02/01/2030", audience=Event.GIRLS))
        self.assertEqual(dict(Event.objects.values_list("name", "audience")), {"A": Event.EVERYONE, "B": Event.GIRLS})

    def test_invalid_post_reshows_form_without_creating(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}),
            self._valid_post_data(end_time="09:00"),  # before start_time, same day
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(Event.objects.count(), 0)

    def test_the_session_rules_shared_with_the_api(self):
        """events.services.session_problems: also what the API's sync checks."""
        self.client.force_login(self.owner)
        url = reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id})
        response = self.client.post(url, self._valid_post_data(places="0", min_age="12", max_age="8"))
        self.assertEqual(set(response.context["form"].errors), {"places", "max_age"})
        self.assertEqual(Event.objects.count(), 0)

    def test_team_choices_are_this_dojos_active_team(self):
        """Anyone active on this dojo's team — including the champion
        themselves — can be put on a session; other dojos' members, requested
        and former members can't."""
        add_member(make_dojo("Antwerp"), make_mentor(username="elsewhere"))
        own_mentor = add_member(self.dojo, make_mentor(username="own"))
        add_member(self.dojo, make_mentor(username="asking"), status=DojoMembership.REQUESTED)
        add_member(self.dojo, make_mentor(username="gone"), status=DojoMembership.DORMANT)
        self.client.force_login(self.owner)

        response = self.client.get(reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}))

        self.assertEqual(
            set(response.context["form"].fields["team"].queryset),
            {own_mentor, self.dojo.champion_membership},
        )

    def test_several_team_members_can_be_invited(self):
        from events.models import TeamInvitation

        mentor_a = add_member(self.dojo, make_mentor(username="a"))
        mentor_b = add_member(self.dojo, make_mentor(username="b"))
        self.client.force_login(self.owner)

        self.client.post(
            reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}),
            self._valid_post_data(team=[str(mentor_a.id), str(mentor_b.id)]),
        )

        # Invited, not on the team until they say yes (events.session_team).
        event = Event.objects.get(dojo=self.dojo)
        self.assertFalse(event.team.exists())
        invited = TeamInvitation.objects.filter(event=event, status=TeamInvitation.INVITED)
        self.assertEqual({invitation.membership for invitation in invited}, {mentor_a, mentor_b})

    def test_template_image_used_when_no_file_uploaded(self):
        self.client.force_login(self.owner)

        response = self.client.post(
            reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}),
            self._valid_post_data(template_image="coding-saturday.svg"),
        )

        self.assertRedirects(response, reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id}))
        event = Event.objects.get(dojo=self.dojo)
        self.assertEqual(event.image.name, "library/events/coding-saturday.svg")


class DojoEventDetailViewTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=timezone.make_aware(datetime(2030, 1, 1, 10, 0)),
            end_time=timezone.make_aware(datetime(2030, 1, 1, 12, 0)),
            places=10,
        )

    def _url(self, event=None):
        return reverse("dojo_event_detail", kwargs={"dojo_id": self.dojo.id, "event_id": (event or self.event).id})

    def _valid_post_data(self, **overrides):
        data = {
            "name": "Renamed session",
            "event_date": "02/02/2030",
            "start_time": "14:00",
            "end_time": "16:30",
            "places": "25",
            "venue_name": "Library",
            "template_image": "",
            "description": "",
            "min_age": "",
            "max_age": "",
            "team": [],
        }
        data.update(overrides)
        return data

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_another_owner_gets_404(self):
        other_owner = make_champion(username="owner2")
        self.client.force_login(other_owner)
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 404)

    def test_event_of_another_dojo_gets_404(self):
        """Owning *a* dojo isn't enough — the event must belong to the dojo
        in the URL, or an owner could edit any event by swapping ids."""
        other_dojo = make_dojo("Antwerp")
        other_event = Event.objects.create(
            name="Elsewhere",
            dojo=other_dojo,
            start_time="2030-01-01T10:00:00Z",
            end_time="2030-01-01T12:00:00Z",
            places=10,
        )
        self.client.force_login(self.owner)
        response = self.client.get(self._url(other_event))
        self.assertEqual(response.status_code, 404)

    def test_raising_the_places_promotes_the_waiting_list(self):
        self.event.places = 1
        self.event.save()
        children = [Ninja.objects.create(name=f"Kid {n}") for n in range(3)]
        for n, child in enumerate(children):
            Registration.objects.create(event=self.event, ninja=child, waiting_list=n > 0, position=n + 1)
        self.client.force_login(self.owner)

        response = self.client.post(self._url(), self._valid_post_data(places="2"))

        self.assertEqual(response.context["promoted"], 1)
        self.assertContains(response, "One child moved from the waiting list")
        waiting = list(
            Registration.objects.filter(event=self.event).order_by("position").values_list("waiting_list", flat=True)
        )
        self.assertEqual(waiting, [False, False, True])

    def test_lowering_the_places_keeps_every_child_with_a_place(self):
        children = [Ninja.objects.create(name=f"Kid {n}") for n in range(3)]
        for n, child in enumerate(children):
            Registration.objects.create(event=self.event, ninja=child, waiting_list=False, position=n + 1)
        self.client.force_login(self.owner)

        response = self.client.post(self._url(), self._valid_post_data(places="1"))

        self.assertEqual(response.context["promoted"], 0)
        self.assertEqual(Registration.objects.filter(event=self.event, waiting_list=False).count(), 3)

    def test_get_prefills_form_from_event(self):
        self.client.force_login(self.owner)

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/dojo_event_detail.html")
        form = response.context["form"]
        self.assertEqual(form.instance, self.event)
        self.assertEqual(form["event_date"].value(), date(2030, 1, 1))
        self.assertEqual(form["start_time"].value(), time(10, 0))
        self.assertEqual(form["end_time"].value(), time(12, 0))

    def test_form_shows_belgian_date_and_time_and_saves_them_back_unchanged(self):
        """The edit form shows dd/mm/yyyy and 24h HH:MM whatever the browser's
        locale, and those exact values save back: an unchanged date used to be
        shown as 2030-01-01, which the form then refused."""
        import re

        self.client.force_login(self.owner)
        html = self.client.get(self._url()).content.decode()
        shown = {
            name: re.search(rf'name="{name}" value="([^"]*)"', html).group(1)
            for name in ("event_date", "start_time", "end_time")
        }
        self.assertEqual(shown, {"event_date": "01/01/2030", "start_time": "10:00", "end_time": "12:00"})
        self.assertNotIn('type="time"', html)

        response = self.client.post(self._url(), self._valid_post_data(**shown))

        self.assertTrue(response.context["saved"], response.context["form"].errors)
        self.event.refresh_from_db()
        self.assertEqual(timezone.localtime(self.event.start_time).strftime("%d/%m/%Y %H:%M"), "01/01/2030 10:00")

    def test_valid_post_saves_changes_in_place(self):
        self.client.force_login(self.owner)

        response = self.client.post(self._url(), self._valid_post_data())

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["saved"])
        self.event.refresh_from_db()
        self.assertEqual(self.event.name, "Renamed session")
        self.assertEqual(self.event.places, 25)
        self.assertEqual(self.event.venue_name, "Library")
        self.assertEqual(timezone.localtime(self.event.start_time).strftime("%d/%m/%Y %H:%M"), "02/02/2030 14:00")
        self.assertEqual(timezone.localtime(self.event.end_time).strftime("%d/%m/%Y %H:%M"), "02/02/2030 16:30")
        # Saving the form never touches status — that's dojo_event_set_status' job.
        self.assertEqual(self.event.status, Event.OPEN)

    def test_invalid_post_reshows_form_without_saving(self):
        self.client.force_login(self.owner)

        response = self.client.post(self._url(), self._valid_post_data(end_time="13:00"))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["saved"])
        self.assertTrue(response.context["form"].errors)
        self.event.refresh_from_db()
        self.assertEqual(self.event.name, "Session")

    def test_event_list_links_to_detail(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id}))
        self.assertContains(response, self._url())


class DojoEventMapPinTests(TestCase):
    """The event form's map pin (geo.widgets.PointPickerWidget): Event.location,
    where the events search counts the session from (events.search.where_held)."""

    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner, location=Point(3.72, 51.05, srid=4326))
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=timezone.make_aware(datetime(2030, 1, 1, 10, 0)),
            end_time=timezone.make_aware(datetime(2030, 1, 1, 12, 0)),
            places=10,
        )
        self.client.force_login(self.owner)

    def _url(self):
        return reverse("dojo_event_detail", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def _post(self, **overrides):
        data = {
            "name": "Session",
            "event_date": "01/01/2030",
            "start_time": "10:00",
            "end_time": "12:00",
            "places": "10",
            "venue_name": "",
            "template_image": "",
            "description": "",
            "min_age": "",
            "max_age": "",
            "team": [],
        }
        data.update(overrides)
        return self.client.post(self._url(), data)

    def test_the_page_shows_the_map_on_our_own_openlayers(self):
        response = self.client.get(self._url())
        self.assertContains(response, 'data-point-picker="id_location"')
        self.assertContains(response, static("geo/vendor/ol-10.9.0/ol.js"))
        self.assertContains(response, static("geo/js/point_picker.js"))
        # The dojo's own point is the map's reference marker.
        self.assertContains(response, '"reference": [3.72, 51.05]')

    def test_the_new_event_page_shows_it_too(self):
        response = self.client.get(reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}))
        self.assertContains(response, 'data-point-picker="id_location"')
        self.assertContains(response, static("geo/js/point_picker.js"))

    def test_posting_a_pin_saves_it(self):
        response = self._post(location='{"type": "Point", "coordinates": [4.35, 50.85]}')
        self.assertEqual(response.status_code, 200)
        self.event.refresh_from_db()
        self.assertEqual(self.event.location.srid, 4326)
        self.assertAlmostEqual(self.event.location.x, 4.35)
        self.assertAlmostEqual(self.event.location.y, 50.85)

    def test_an_empty_pin_clears_it(self):
        Event.objects.filter(pk=self.event.pk).update(location=Point(4.35, 50.85, srid=4326))
        self._post(location="")
        self.event.refresh_from_db()
        self.assertIsNone(self.event.location)

    def test_saving_without_touching_the_map_keeps_the_pin(self):
        """Without JavaScript the hidden input still sends the stored value back."""
        Event.objects.filter(pk=self.event.pk).update(location=Point(4.35, 50.85, srid=4326))
        response = self.client.get(self._url())
        value = response.context["form"]["location"].value()
        self._post(location=response.context["form"].fields["location"].widget.serialize(value))
        self.event.refresh_from_db()
        self.assertAlmostEqual(self.event.location.x, 4.35)

    def test_something_that_isnt_a_point_is_refused(self):
        response = self._post(location='{"type": "LineString", "coordinates": [[4, 50], [5, 51]]}')
        self.assertTrue(response.context["form"].errors.get("location"))
        self.event.refresh_from_db()
        self.assertIsNone(self.event.location)


class DojoEventAttendanceViewTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time="2030-01-01T10:00:00Z",
            end_time="2030-01-01T12:00:00Z",
            places=10,
        )
        self.zoe = Registration.objects.create(
            event=self.event, ninja=Ninja.objects.create(name="Zoe"), waiting_list=False, position=1
        )
        self.anna = Registration.objects.create(
            event=self.event, ninja=Ninja.objects.create(name="Anna"), waiting_list=False, position=2
        )
        self.waitlisted = Registration.objects.create(
            event=self.event, ninja=Ninja.objects.create(name="Waitlisted"), waiting_list=True, position=3
        )

    def _page_url(self, event=None):
        return reverse("dojo_event_attendance", kwargs={"dojo_id": self.dojo.id, "event_id": (event or self.event).id})

    def _mark_url(self, registration):
        return reverse(
            "dojo_event_attendance_mark",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": self.event.id,
                "registration_id": registration.id,
            },
        )

    def _mark_all_url(self):
        return reverse("dojo_event_attendance_mark_all", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(self._page_url())
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_rows_show_how_each_child_comes_to_this_dojo(self):
        from events.models import NinjaEngagement

        NinjaEngagement.objects.create(
            ninja=self.zoe.ninja,
            dojo=self.dojo,
            stage=NinjaEngagement.AT_RISK,
            attended_180d=2,
            offered_180d=6,
            missed_in_a_row=3,
            computed_on=timezone.localdate(),
        )
        self.client.force_login(self.owner)
        response = self.client.get(self._page_url())
        self.assertContains(response, "At risk")
        self.assertContains(
            response, "Came to 2 of the 6 sessions meant for them in the last 180 days; missed the last 3."
        )
        # Still there after marking the row (the row is re-rendered on its own).
        response = self.client.post(self._mark_url(self.zoe), {"attended": "present"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "At risk")

    def test_another_owner_gets_404_everywhere(self):
        other_owner = make_champion(username="owner2")
        self.client.force_login(other_owner)
        self.assertEqual(self.client.get(self._page_url()).status_code, 404)
        self.assertEqual(self.client.post(self._mark_url(self.zoe), {"attended": "present"}).status_code, 404)
        self.assertEqual(self.client.post(self._mark_all_url()).status_code, 404)
        self.zoe.refresh_from_db()
        self.assertIsNone(self.zoe.attended)

    def test_event_of_another_dojo_gets_404(self):
        other_event = Event.objects.create(
            name="Elsewhere",
            dojo=make_dojo("Antwerp"),
            start_time="2030-01-01T10:00:00Z",
            end_time="2030-01-01T12:00:00Z",
            places=10,
        )
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self._page_url(other_event)).status_code, 404)

    def test_registration_of_another_event_gets_404(self):
        """The registration id must belong to the event in the URL, or an
        owner could mark attendance on another dojo's session."""
        other_event = Event.objects.create(
            name="Elsewhere",
            dojo=make_dojo("Antwerp"),
            start_time="2030-01-01T10:00:00Z",
            end_time="2030-01-01T12:00:00Z",
            places=10,
        )
        other_registration = Registration.objects.create(
            event=other_event, ninja=Ninja.objects.create(name="Other"), waiting_list=False, position=1
        )
        self.client.force_login(self.owner)

        response = self.client.post(self._mark_url(other_registration), {"attended": "present"})

        self.assertEqual(response.status_code, 404)
        other_registration.refresh_from_db()
        self.assertIsNone(other_registration.attended)

    def test_page_lists_confirmed_registrations_alphabetically(self):
        self.client.force_login(self.owner)

        response = self.client.get(self._page_url())

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/dojo_event_attendance.html")
        self.assertEqual(response.context["registrations"], [self.anna, self.zoe])
        self.assertNotContains(response, "Waitlisted")

    def test_event_detail_links_to_attendance(self):
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("dojo_event_detail", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})
        )
        self.assertContains(response, self._page_url())

    def test_mark_present_absent_and_clear(self):
        self.client.force_login(self.owner)
        for value, expected in [("present", True), ("absent", False), ("none", None)]:
            with self.subTest(value=value):
                response = self.client.post(self._mark_url(self.zoe), {"attended": value})
                self.assertRedirects(response, self._page_url())
                self.zoe.refresh_from_db()
                self.assertEqual(self.zoe.attended, expected)

    def test_unknown_value_is_ignored(self):
        self.client.force_login(self.owner)
        self.client.post(self._mark_url(self.zoe), {"attended": "maybe"})
        self.zoe.refresh_from_db()
        self.assertIsNone(self.zoe.attended)

    def test_get_does_not_mark(self):
        self.client.force_login(self.owner)
        self.client.get(self._mark_url(self.zoe), {"attended": "present"})
        self.zoe.refresh_from_db()
        self.assertIsNone(self.zoe.attended)

    def test_waitlisted_registration_cannot_be_marked(self):
        self.client.force_login(self.owner)
        response = self.client.post(self._mark_url(self.waitlisted), {"attended": "present"})
        self.assertEqual(response.status_code, 404)

    def test_htmx_mark_returns_row_and_oob_summary(self):
        self.client.force_login(self.owner)

        response = self.client.post(self._mark_url(self.zoe), {"attended": "present"}, HTTP_HX_REQUEST="true")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/partials/_attendance_row.html")
        content = response.content.decode()
        self.assertIn(f'id="attendance-row-{self.zoe.id}"', content)
        self.assertIn('hx-swap-oob="true"', content)
        self.assertIn("1 of 2 present", content)

    def test_mark_all_marks_only_confirmed_registrations(self):
        self.anna.attended = False
        self.anna.save(update_fields=["attended"])
        self.client.force_login(self.owner)

        response = self.client.post(self._mark_all_url())

        self.assertRedirects(response, self._page_url())
        self.zoe.refresh_from_db()
        self.anna.refresh_from_db()
        self.waitlisted.refresh_from_db()
        self.assertTrue(self.zoe.attended)
        self.assertTrue(self.anna.attended)
        self.assertIsNone(self.waitlisted.attended)

    def test_htmx_mark_all_returns_attendance_block(self):
        self.client.force_login(self.owner)

        response = self.client.post(self._mark_all_url(), HTTP_HX_REQUEST="true")

        self.assertTemplateUsed(response, "dojos/partials/_attendance.html")
        self.assertContains(response, "2 of 2 present")


class DojoEventSetStatusViewTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.DRAFT,
            start_time="2030-01-01T10:00:00Z",
            end_time="2030-01-01T12:00:00Z",
            places=10,
        )

    def _url(self, event=None):
        return reverse("dojo_event_set_status", kwargs={"dojo_id": self.dojo.id, "event_id": (event or self.event).id})

    def _set_status(self, status):
        self.event.status = status
        self.event.save(update_fields=["status"])

    def test_anonymous_redirected_to_login(self):
        response = self.client.post(self._url(), {"status": Event.OPEN})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.DRAFT)

    def test_another_owner_gets_404(self):
        other_owner = make_champion(username="owner2")
        self.client.force_login(other_owner)
        response = self.client.post(self._url(), {"status": Event.OPEN})
        self.assertEqual(response.status_code, 404)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.DRAFT)

    def test_publish_moves_draft_to_open(self):
        self.client.force_login(self.owner)
        response = self.client.post(self._url(), {"status": Event.OPEN})
        self.assertRedirects(response, reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id}))
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.OPEN)

    def test_every_status_reachable_from_every_other(self):
        """Not a one-way lifecycle — the owner can set any status from any
        other, including reopening a closed event and pulling one back to
        draft."""
        self.client.force_login(self.owner)
        statuses = [Event.DRAFT, Event.OPEN, Event.CLOSED]
        for from_status in statuses:
            for to_status in statuses:
                with self.subTest(from_status=from_status, to_status=to_status):
                    self._set_status(from_status)
                    self.client.post(self._url(), {"status": to_status})
                    self.event.refresh_from_db()
                    self.assertEqual(self.event.status, to_status)

    def test_closed_event_can_be_reopened(self):
        self._set_status(Event.CLOSED)
        self.client.force_login(self.owner)

        self.client.post(self._url(), {"status": Event.OPEN})

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.OPEN)
        self.assertTrue(self.event.registration_open)

    def test_back_to_draft_keeps_registrations(self):
        self._set_status(Event.OPEN)
        ninja = Ninja.objects.create(name="Kid")
        Registration.objects.create(event=self.event, ninja=ninja, waiting_list=False, position=1)
        self.client.force_login(self.owner)

        self.client.post(self._url(), {"status": Event.DRAFT})

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.DRAFT)
        self.assertEqual(self.event.registration_set.count(), 1)

    def test_unknown_status_is_ignored(self):
        self.client.force_login(self.owner)
        self.client.post(self._url(), {"status": "archived"})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.DRAFT)

    def test_get_does_not_change_status(self):
        self.client.force_login(self.owner)
        self.client.get(self._url(), {"status": Event.OPEN})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.DRAFT)

    def test_redirects_to_safe_next_url(self):
        self.client.force_login(self.owner)
        detail_url = reverse("dojo_event_detail", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

        response = self.client.post(self._url(), {"status": Event.OPEN, "next": detail_url})

        self.assertRedirects(response, detail_url)

    def test_ignores_offsite_next_url(self):
        self.client.force_login(self.owner)

        response = self.client.post(self._url(), {"status": Event.OPEN, "next": "https://evil.example/"})

        self.assertRedirects(response, reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id}))


class AdminNavDojoSwitcherTests(TestCase):
    """The dropdown in the admin sidebar's brand area
    (dojos/templates/dojos/_admin_base.html) that lets an owner of more
    than one dojo switch between them — only rendered at all once there's
    something to switch to."""

    def test_single_dojo_owner_sees_no_switcher(self):
        owner = make_champion(username="owner1")
        dojo = make_dojo("Ghent", champion=owner)
        self.client.force_login(owner)

        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": dojo.id}))

        self.assertNotContains(response, "data-cd-adminnav-switcher")
        self.assertContains(response, "Ghent")

    def test_multi_dojo_owner_sees_switcher_listing_every_dojo(self):
        owner = make_champion(username="owner1")
        ghent = make_dojo("Ghent", champion=owner)
        antwerp = make_dojo("Antwerp", champion=owner)
        self.client.force_login(owner)

        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": ghent.id}))

        self.assertContains(response, "data-cd-adminnav-switcher")
        self.assertContains(response, "Ghent")
        self.assertContains(response, "Antwerp")
        # The switch-target link for the *other* dojo stays on the same
        # screen (the dashboard here) rather than always landing on one page.
        self.assertContains(response, reverse("dojo_dashboard", kwargs={"dojo_id": antwerp.id}))

    def test_switch_links_go_to_manage_when_on_settings(self):
        owner = make_champion(username="owner1")
        ghent = make_dojo("Ghent", champion=owner)
        antwerp = make_dojo("Antwerp", champion=owner)
        self.client.force_login(owner)

        response = self.client.get(reverse("dojo_manage", kwargs={"dojo_id": ghent.id}))

        self.assertContains(response, reverse("dojo_manage", kwargs={"dojo_id": antwerp.id}))

    def test_dojos_owned_by_someone_else_are_not_listed(self):
        owner = make_champion(username="owner1")
        other_owner = make_champion(username="owner2")
        dojo = make_dojo("Ghent", champion=owner)
        make_dojo("Antwerp", champion=other_owner)
        self.client.force_login(owner)

        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": dojo.id}))

        self.assertNotContains(response, "data-cd-adminnav-switcher")
        self.assertNotContains(response, "Antwerp")


class HelperDojoAccessTests(TestCase):
    """An active mentor membership (dojos.DojoMembership) gets the dojo's
    admin area (dojos.access) — with every capability a champion has except
    the dojo's lifecycle, and each one can be taken away via
    ROLE_CAPABILITIES."""

    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.helper = make_mentor(username="helper1", first_name="Hanna", last_name="Helper")
        add_member(self.dojo, self.helper)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.DRAFT,
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        self.registration = Registration.objects.create(
            event=self.event, ninja=Ninja.objects.create(name="Mila"), waiting_list=False, position=1
        )

    def _kw(self, **extra):
        return {"dojo_id": self.dojo.id, **extra}

    def _page_urls(self):
        event_kw = self._kw(event_id=self.event.id)
        return {
            "dashboard": reverse("dojo_dashboard", kwargs=self._kw()),
            "events": reverse("dojo_event_list", kwargs=self._kw()),
            "settings": reverse("dojo_manage", kwargs=self._kw()),
            "create": reverse("dojo_event_create", kwargs=self._kw()),
            "detail": reverse("dojo_event_detail", kwargs=event_kw),
            "attendance": reverse("dojo_event_attendance", kwargs=event_kw),
        }

    def test_helper_can_open_every_admin_page(self):
        self.client.force_login(self.helper)
        for name, url in self._page_urls().items():
            with self.subTest(page=name):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_helper_can_change_status_and_mark_attendance(self):
        self.client.force_login(self.helper)

        self.client.post(
            reverse("dojo_event_set_status", kwargs=self._kw(event_id=self.event.id)), {"status": Event.OPEN}
        )
        self.client.post(
            reverse(
                "dojo_event_attendance_mark",
                kwargs=self._kw(event_id=self.event.id, registration_id=self.registration.id),
            ),
            {"attended": "present"},
        )

        self.event.refresh_from_db()
        self.registration.refresh_from_db()
        self.assertEqual(self.event.status, Event.OPEN)
        self.assertTrue(self.registration.attended)

    def test_sidebar_shows_helper_role_and_name(self):
        self.client.force_login(self.helper)

        response = self.client.get(reverse("dojo_dashboard", kwargs=self._kw()))

        self.assertEqual(response.context["dojo_access"].role, access.MENTOR)
        self.assertContains(response, '<p class="cd-admin-nav__brand-role caption">Mentor</p>', html=True)
        self.assertContains(response, "Hanna Helper")

    def test_owner_sees_owner_role(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("dojo_dashboard", kwargs=self._kw()))
        self.assertEqual(response.context["dojo_access"].role, access.CHAMPION)
        self.assertContains(response, '<p class="cd-admin-nav__brand-role caption">Champion</p>', html=True)

    def test_helper_of_another_dojo_gets_404(self):
        other_dojo = make_dojo("Antwerp")
        self.client.force_login(self.helper)
        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": other_dojo.id}))
        self.assertEqual(response.status_code, 404)

    def test_helper_at_several_dojos_can_open_and_switch_between_each(self):
        """Same flexibility as an owner of several dojos: one membership per
        dojo, each opening that dojo's admin area."""
        antwerp = make_dojo("Antwerp", champion=make_champion(username="owner2"))
        add_member(antwerp, self.helper)
        self.client.force_login(self.helper)

        ghent_page = self.client.get(reverse("dojo_dashboard", kwargs=self._kw()))
        antwerp_page = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": antwerp.id}))

        self.assertEqual(ghent_page.status_code, 200)
        self.assertEqual(antwerp_page.status_code, 200)
        self.assertEqual(antwerp_page.context["dojo_access"].role, access.MENTOR)
        self.assertContains(ghent_page, "data-cd-adminnav-switcher")
        self.assertContains(ghent_page, reverse("dojo_dashboard", kwargs={"dojo_id": antwerp.id}))
        self.assertEqual(list(access.accessible_dojos(self.helper)), [antwerp, self.dojo])

    def test_one_profile_per_helper_per_dojo(self):
        with self.assertRaises(IntegrityError):
            add_member(self.dojo, self.helper)

    def test_youth_mentor_gets_no_admin_access(self):
        """Youth mentors are ninjas: on the team, never in the admin area
        (it shows other children's details)."""
        kid = User.objects.create(username="kid", account_type=User.NINJA)
        add_member(self.dojo, kid, DojoMembership.YOUTH_MENTOR)
        self.client.force_login(kid)
        response = self.client.get(reverse("dojo_dashboard", kwargs=self._kw()))
        self.assertEqual(response.status_code, 404)

    def test_requested_or_former_membership_gets_no_access(self):
        for status in (DojoMembership.REQUESTED, DojoMembership.DORMANT):
            with self.subTest(status=status):
                user = make_mentor(username=f"u-{status}")
                add_member(self.dojo, user, status=status)
                self.client.force_login(user)
                response = self.client.get(reverse("dojo_dashboard", kwargs=self._kw()))
                self.assertEqual(response.status_code, 404)

    def test_mentor_with_lapsed_check_gets_no_access(self):
        self.helper.background_check_expires_at = timezone.now() - timedelta(days=1)
        self.helper.save(update_fields=["background_check_expires_at"])
        self.assertIsNone(access.dojo_role(self.helper, self.dojo))
        self.assertEqual(list(access.accessible_dojos(self.helper)), [])

    def test_mentor_cannot_manage_the_dojo_lifecycle(self):
        self.client.force_login(self.helper)
        response = self.client.post(
            reverse("dojo_set_lifecycle", kwargs=self._kw()),
            {"action": "archive"},
        )
        self.assertEqual(response.status_code, 403)
        self.dojo.refresh_from_db()
        self.assertEqual(self.dojo.status, Dojo.ACTIVE)

    def test_switcher_lists_owned_and_helped_dojos(self):
        """One account that owns one dojo and helps at another can switch
        between both, with the right role shown on each."""
        antwerp = make_dojo("Antwerp", champion=make_champion(username="owner2"))
        bruges_owner = make_champion(username="both")
        bruges = make_dojo("Bruges", champion=bruges_owner)
        # One account: champion of Bruges, mentor at Antwerp — no second login.
        add_member(antwerp, bruges_owner)
        self.client.force_login(bruges_owner)

        bruges_page = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": bruges.id}))
        antwerp_page = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": antwerp.id}))

        self.assertContains(bruges_page, "data-cd-adminnav-switcher")
        self.assertContains(bruges_page, reverse("dojo_dashboard", kwargs={"dojo_id": antwerp.id}))
        self.assertNotContains(bruges_page, reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(bruges_page.context["dojo_access"].role, access.CHAMPION)
        self.assertEqual(antwerp_page.context["dojo_access"].role, access.MENTOR)

    def test_restricted_helper_is_blocked_from_each_capability(self):
        """With every capability removed, a helper keeps the dashboard, the
        Attendance page and the events list (read-only) but gets a 403 everywhere else, and the
        sidebar/buttons for those capabilities are hidden."""
        self.client.force_login(self.helper)
        urls = self._page_urls()
        event_kw = self._kw(event_id=self.event.id)
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: frozenset()}):
            for name in ("settings", "create", "detail", "attendance"):
                with self.subTest(page=name):
                    self.assertEqual(self.client.get(urls[name]).status_code, 403)
            self.assertEqual(
                self.client.post(
                    reverse("dojo_event_set_status", kwargs=event_kw), {"status": Event.OPEN}
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    reverse(
                        "dojo_event_attendance_mark",
                        kwargs=self._kw(event_id=self.event.id, registration_id=self.registration.id),
                    ),
                    {"attended": "present"},
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(reverse("dojo_event_attendance_mark_all", kwargs=event_kw)).status_code, 403
            )

            dashboard = self.client.get(urls["dashboard"])
            attendance_page = self.client.get(reverse("dojo_attendance", kwargs=self._kw()))
            events = self.client.get(urls["events"])

        self.assertEqual(dashboard.status_code, 200)
        # Exact hrefs: the Team page lives under /manage/team/, so a plain
        # substring check for the settings URL would match that link too.
        self.assertNotContains(dashboard, f'href="{urls["settings"]}"')
        self.assertNotContains(dashboard, f'href="{urls["create"]}"')
        self.assertNotContains(dashboard, "Take attendance")
        self.assertEqual(attendance_page.status_code, 200)
        self.assertNotContains(attendance_page, "Mark all present")
        self.assertContains(attendance_page, "Not marked")
        self.assertEqual(events.status_code, 200)
        # Exact hrefs: the places count links to the session's Registrations
        # page (every role), whose URL starts with the detail URL.
        self.assertNotContains(events, f'href="{urls["detail"]}"')
        self.assertNotContains(events, f'href="{urls["attendance"]}"')
        self.event.refresh_from_db()
        self.registration.refresh_from_db()
        self.assertEqual(self.event.status, Event.DRAFT)
        self.assertIsNone(self.registration.attended)

    def test_single_capability_can_be_removed(self):
        self.client.force_login(self.helper)
        restricted = access.ALL_CAPABILITIES - {access.EDIT_SETTINGS}
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: restricted}):
            self.assertEqual(self.client.get(self._page_urls()["settings"]).status_code, 403)
            self.assertEqual(self.client.get(self._page_urls()["create"]).status_code, 200)

    def test_owner_unaffected_by_helper_restrictions(self):
        self.client.force_login(self.owner)
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: frozenset()}):
            self.assertEqual(self.client.get(self._page_urls()["settings"]).status_code, 200)

    def test_nav_offers_helping_at_another_dojo(self):
        self.client.force_login(self.helper)
        response = self.client.get(reverse("home"))
        # Approved mentors ask to join from a dojo's own page, so the link
        # goes to the dojo finder rather than a new application.
        self.assertContains(response, "Help at another dojo")
        self.assertContains(response, f'href="{reverse("dojo_list")}"')

    def test_nav_manage_link_and_login_redirect_go_to_helpers_dojo(self):
        """Both go through the management area's landing (/manage/,
        pages.manage), which opens the helper's dojo."""
        dashboard_url = reverse("dojo_dashboard", kwargs=self._kw())
        self.client.force_login(self.helper)

        self.assertContains(self.client.get(reverse("home")), f'href="{reverse("manage_home")}"')
        self.assertRedirects(self.client.get(reverse("login")), reverse("manage_home"), target_status_code=302)
        self.assertRedirects(self.client.get(reverse("manage_home")), dashboard_url)


class NotificationBellTests(TestCase):
    """The bell's real-data wiring (dojos._notification_context, rendered
    via dojos/templates/dojos/partials/_notification_bell.html) — see
    notifications.tests for notify() itself and NotificationConsumerTests
    below for the live-push side."""

    def setUp(self):
        self.owner = make_champion(username="owner1", email="owner@example.com")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.other_dojo = make_dojo("Antwerp", champion=self.owner)

    def test_dashboard_only_shows_this_dojos_notifications(self):
        notify(self.owner, "About Ghent", dojo=self.dojo)
        notify(self.owner, "About Antwerp", dojo=self.other_dojo)
        self.client.force_login(self.owner)

        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.id}))

        self.assertContains(response, "About Ghent")
        self.assertNotContains(response, "About Antwerp")
        self.assertEqual(response.context["unread_count"], 1)

    def test_empty_state(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.id}))
        self.assertContains(response, "You're all caught up.")

    def test_another_recipients_notifications_never_show(self):
        other_owner = make_champion(username="owner2")
        notify(other_owner, "Not yours", dojo=self.dojo)
        self.client.force_login(self.owner)

        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.id}))

        self.assertNotContains(response, "Not yours")


class MarkAllNotificationsReadTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.other_dojo = make_dojo("Antwerp", champion=self.owner)

    def test_marks_only_this_dojos_unread_notifications_read(self):
        n1 = notify(self.owner, "One", dojo=self.dojo)
        n2 = notify(self.owner, "Two", dojo=self.dojo)
        other_dojo_notification = notify(self.owner, "Elsewhere", dojo=self.other_dojo)
        self.client.force_login(self.owner)

        response = self.client.post(reverse("mark_all_notifications_read", kwargs={"dojo_id": self.dojo.id}))

        self.assertEqual(response.status_code, 200)
        n1.refresh_from_db()
        n2.refresh_from_db()
        other_dojo_notification.refresh_from_db()
        self.assertTrue(n1.read)
        self.assertTrue(n2.read)
        self.assertFalse(other_dojo_notification.read)

    def test_anonymous_redirected_to_login(self):
        response = self.client.post(reverse("mark_all_notifications_read", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_another_owner_gets_404(self):
        other_owner = make_champion(username="owner2")
        self.client.force_login(other_owner)
        response = self.client.post(reverse("mark_all_notifications_read", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 404)


class OpenNotificationViewTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)

    def test_marks_read_and_redirects_to_its_url(self):
        notification = notify(self.owner, "Something", url="/somewhere/specific/", dojo=self.dojo)
        self.client.force_login(self.owner)

        response = self.client.get(
            reverse("open_notification", kwargs={"dojo_id": self.dojo.id, "notification_id": notification.id})
        )

        self.assertRedirects(response, "/somewhere/specific/", fetch_redirect_response=False)
        notification.refresh_from_db()
        self.assertTrue(notification.read)

    def test_blank_url_falls_back_to_the_dashboard(self):
        notification = notify(self.owner, "Something", dojo=self.dojo)
        self.client.force_login(self.owner)

        response = self.client.get(
            reverse("open_notification", kwargs={"dojo_id": self.dojo.id, "notification_id": notification.id})
        )

        self.assertRedirects(response, reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.id}))

    def test_another_recipients_notification_is_404_even_for_the_dojo_owner(self):
        """Read state is per-recipient — one owner must not be able to mark
        a co-owner's copy of a dojo-level notification read, even though
        they both legitimately manage this dojo."""
        other_owner = make_champion(username="owner2")
        notification = notify(other_owner, "Not yours", dojo=self.dojo)
        self.client.force_login(self.owner)

        response = self.client.get(
            reverse("open_notification", kwargs={"dojo_id": self.dojo.id, "notification_id": notification.id})
        )

        self.assertEqual(response.status_code, 404)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class NotificationConsumerTests(TransactionTestCase):
    """notifications.consumers.NotificationConsumer — the live-push side of
    the bell. Uses channels' InMemoryChannelLayer instead of the real
    Redis-backed one (website.settings.CHANNEL_LAYERS) so these don't need
    an actual Redis running, same reasoning as notifications.tests'
    fail-open coverage for notify() itself.

    TransactionTestCase, not TestCase: the consumer's DB access
    (database_sync_to_async) runs on a separate thread with its own
    connection, which a TestCase's wrapping transaction (held open on the
    main thread's connection) is invisible to — setUp()'s owner/dojo rows
    would simply not exist as far as that thread's connection is
    concerned. TransactionTestCase commits for real instead, so every
    thread sees the same data (and resets via truncation between tests,
    which is why it's the documented choice for Channels consumer tests
    that touch the database)."""

    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)

    async def test_owner_connection_is_accepted(self):
        communicator = WebsocketCommunicator(
            NotificationConsumer.as_asgi(), f"/ws/dojos/{self.dojo.id}/notifications/"
        )
        communicator.scope["url_route"] = {"kwargs": {"dojo_id": self.dojo.id}}
        communicator.scope["user"] = self.owner
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        await communicator.disconnect()

    async def test_helper_connection_is_accepted(self):
        helper = await sync_to_async(make_mentor)(username="helper1")
        await sync_to_async(add_member)(self.dojo, helper)
        communicator = WebsocketCommunicator(
            NotificationConsumer.as_asgi(), f"/ws/dojos/{self.dojo.id}/notifications/"
        )
        communicator.scope["url_route"] = {"kwargs": {"dojo_id": self.dojo.id}}
        communicator.scope["user"] = helper
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        await communicator.disconnect()

    async def test_non_owner_connection_is_refused(self):
        other_owner = await sync_to_async(make_champion)(username="owner2")
        communicator = WebsocketCommunicator(
            NotificationConsumer.as_asgi(), f"/ws/dojos/{self.dojo.id}/notifications/"
        )
        communicator.scope["url_route"] = {"kwargs": {"dojo_id": self.dojo.id}}
        communicator.scope["user"] = other_owner
        connected, _ = await communicator.connect()
        self.assertFalse(connected)

    async def test_notify_pushes_a_rendered_fragment_to_the_open_connection(self):
        communicator = WebsocketCommunicator(
            NotificationConsumer.as_asgi(), f"/ws/dojos/{self.dojo.id}/notifications/"
        )
        communicator.scope["url_route"] = {"kwargs": {"dojo_id": self.dojo.id}}
        communicator.scope["user"] = self.owner
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        await sync_to_async(notify)(self.owner, "Pushed live", dojo=self.dojo)

        message = await communicator.receive_from()
        self.assertIn("Pushed live", message)
        self.assertIn('id="notif-admin-page"', message)
        self.assertIn("hx-swap-oob", message)

        await communicator.disconnect()

    async def test_the_sign_in_policy_applies_to_the_socket(self):
        """accounts.sign_in: a champion whose role needs two-step login gets
        the socket only from a session that passed it."""
        from django_otp import DEVICE_ID_SESSION_KEY
        from django_otp.plugins.otp_totp.models import TOTPDevice

        from accounts.models import SignInRequirement
        from accounts.sign_in import clear_policy_cache

        self.addCleanup(clear_policy_cache)  # cached; the test's flush sends no signal
        await sync_to_async(SignInRequirement.objects.create)(
            role=SignInRequirement.CHAMPION,
            level=SignInRequirement.TWO_STEP,
        )
        device = await sync_to_async(TOTPDevice.objects.create)(user=self.owner, name="default")

        async def connect(session):
            communicator = WebsocketCommunicator(
                NotificationConsumer.as_asgi(), f"/ws/dojos/{self.dojo.id}/notifications/"
            )
            communicator.scope["url_route"] = {"kwargs": {"dojo_id": self.dojo.id}}
            communicator.scope["user"] = self.owner
            communicator.scope["session"] = session
            connected, _ = await communicator.connect()
            if connected:
                await communicator.disconnect()
            return connected

        self.assertFalse(await connect({}))
        self.assertTrue(await connect({DEVICE_ID_SESSION_KEY: device.persistent_id}))


class TeamMemberDetailViewTests(TestCase):
    """The organisation's team details page (content.OrganisationTeamMember,
    display only — e.g. "Member of the board")."""

    def test_listed_member_renders_with_position(self):
        member = OrganisationTeamMember.objects.create(
            name="Board Person",
            position="Member of the board",
            focus_areas="Finance, Grants",
        )
        response = self.client.get(reverse("team_member_detail", kwargs={"member_id": member.id}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Member of the board")
        self.assertEqual(response.context["focus_areas"], ["Finance", "Grants"])

    def test_hidden_member_is_404(self):
        member = OrganisationTeamMember.objects.create(name="Hidden", position="Treasurer", is_public=False)
        response = self.client.get(reverse("team_member_detail", kwargs={"member_id": member.id}))
        self.assertEqual(response.status_code, 404)

    def test_homepage_lists_public_members_in_order(self):
        OrganisationTeamMember.objects.create(name="Second", position="Treasurer", order=2)
        OrganisationTeamMember.objects.create(name="First", position="Chair", order=1)
        OrganisationTeamMember.objects.create(name="Hidden", position="Secretary", is_public=False)
        cache.clear()
        response = self.client.get(reverse("home"))
        self.assertEqual([m.name for m in response.context["team"]], ["First", "Second"])


class JoinRequestTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.mentor = make_mentor(username="mentor1", first_name="Mia")
        self.url = reverse("dojo_join_request", kwargs={"dojo_id": self.dojo.id})

    def test_approved_mentor_sees_button_and_can_ask(self):
        self.client.force_login(self.mentor)
        page = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(page.context["join_state"], "can_request")

        with patch("dojos.team.notify") as mock_notify:
            self.client.post(self.url)

        membership = DojoMembership.objects.get(dojo=self.dojo, user=self.mentor)
        self.assertEqual(membership.status, DojoMembership.REQUESTED)
        self.assertEqual({c.args[0].pk for c in mock_notify.call_args_list}, {self.owner.pk})

    def test_plain_account_cannot_ask(self):
        parent = User.objects.create(username="parent")
        self.client.force_login(parent)
        page = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": self.dojo.id}))
        self.assertIsNone(page.context["join_state"])
        self.client.post(self.url)
        self.assertFalse(DojoMembership.objects.filter(user=parent).exists())

    def test_cannot_ask_twice(self):
        self.client.force_login(self.mentor)
        self.client.post(self.url)
        self.client.post(self.url)
        self.assertEqual(DojoMembership.objects.filter(user=self.mentor).count(), 1)

    def test_former_member_rejoins_on_the_same_row(self):
        membership = add_member(self.dojo, self.mentor, status=DojoMembership.DORMANT)
        self.client.force_login(self.mentor)
        self.client.post(self.url)
        membership.refresh_from_db()
        self.assertEqual(membership.status, DojoMembership.REQUESTED)
        self.assertEqual(DojoMembership.objects.filter(user=self.mentor).count(), 1)


class TeamManagementTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.mentor_account = make_mentor(username="mentor1", email="mentor1@example.com")
        self.mentor = add_member(self.dojo, self.mentor_account)
        self.action_url = reverse("dojo_team_action", kwargs={"dojo_id": self.dojo.id})

    def _post(self, user, **data):
        self.client.force_login(user)
        return self.client.post(self.action_url, data)

    def test_team_page_renders_for_team(self):
        self.client.force_login(self.mentor_account)
        response = self.client.get(reverse("dojo_team_manage", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.context["active_members"]), {self.dojo.champion_membership, self.mentor})

    def test_mentor_can_accept_and_decline_requests(self):
        asking = add_member(self.dojo, make_mentor(username="a"), status=DojoMembership.REQUESTED)
        first_timer = add_member(self.dojo, make_mentor(username="b"), status=DojoMembership.REQUESTED)

        self._post(self.mentor_account, action="accept", membership_id=asking.id)
        self._post(self.mentor_account, action="decline", membership_id=first_timer.id)

        asking.refresh_from_db()
        self.assertEqual(asking.status, DojoMembership.ACTIVE)
        self.assertEqual(asking.decided_by_id, self.mentor_account.pk)
        self.assertIsNotNone(asking.joined_at)
        # A declined first-time request is simply removed.
        self.assertFalse(DojoMembership.objects.filter(id=first_timer.id).exists())

    def test_add_mentor_by_email_requires_an_approved_mentor(self):
        approved = make_mentor(username="c", email="approved@example.com")
        User.objects.create(username="d", email="plain@example.com")

        self._post(self.owner, action="add_mentor", email="approved@example.com")
        self._post(self.owner, action="add_mentor", email="plain@example.com")

        self.assertTrue(self.dojo.memberships.active().filter(user=approved).exists())
        self.assertFalse(self.dojo.memberships.filter(user__email="plain@example.com").exists())

    def test_promote_ninja_to_youth_mentor(self):
        kid_login = User.objects.create(username="kid", account_type=User.NINJA)
        Ninja.objects.create(name="Kid", account=kid_login, home_dojo=self.dojo)
        ninja = Ninja.objects.get(account=kid_login)

        self._post(self.mentor_account, action="promote", ninja_id=ninja.id)

        membership = DojoMembership.objects.get(dojo=self.dojo, user=kid_login)
        self.assertEqual(membership.role, DojoMembership.YOUTH_MENTOR)
        self.assertEqual(membership.promoted_by, self.mentor)

    def test_cannot_promote_a_ninja_unrelated_to_this_dojo(self):
        kid_login = User.objects.create(username="kid", account_type=User.NINJA)
        ninja = Ninja.objects.create(name="Kid", account=kid_login, home_dojo=make_dojo("Elsewhere"))
        response = self._post(self.owner, action="promote", ninja_id=ninja.id)
        self.assertEqual(response.status_code, 404)
        self.assertFalse(DojoMembership.objects.filter(user=kid_login).exists())

    def test_remove_member_goes_dormant_and_champion_cannot_be_removed(self):
        self._post(self.owner, action="remove", membership_id=self.mentor.id)
        self._post(self.mentor_account, action="remove", membership_id=self.dojo.champion_membership.id)

        self.mentor.refresh_from_db()
        self.assertEqual(self.mentor.status, DojoMembership.DORMANT)
        self.assertIsNotNone(self.dojo.champion_membership)

    def test_mentor_can_leave_but_champion_cannot(self):
        response = self._post(self.mentor_account, action="leave")
        self.assertRedirects(response, reverse("account_home"))
        self.mentor.refresh_from_db()
        self.assertEqual(self.mentor.status, DojoMembership.DORMANT)

        self._post(self.owner, action="leave")
        self.assertEqual(self.dojo.champion.pk, self.owner.pk)

    def test_champion_transfers_to_an_active_mentor(self):
        self._post(self.owner, action="transfer", membership_id=self.mentor.id)

        self.assertEqual(self.dojo.champion.pk, self.mentor_account.pk)
        old = DojoMembership.objects.get(dojo=self.dojo, user=self.owner)
        self.assertEqual((old.role, old.status), (DojoMembership.MENTOR, DojoMembership.ACTIVE))

    def test_only_the_champion_can_transfer(self):
        other = add_member(self.dojo, make_mentor(username="e"))
        response = self._post(self.mentor_account, action="transfer", membership_id=other.id)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.dojo.champion.pk, self.owner.pk)

    def test_mentor_without_manage_team_is_blocked(self):
        asking = add_member(self.dojo, make_mentor(username="f"), status=DojoMembership.REQUESTED)
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: frozenset()}):
            response = self._post(self.mentor_account, action="accept", membership_id=asking.id)
        self.assertEqual(response.status_code, 403)
        asking.refresh_from_db()
        self.assertEqual(asking.status, DojoMembership.REQUESTED)


class DojoLifecycleTests(TestCase):
    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner, status=Dojo.DRAFT)
        self.url = reverse("dojo_set_lifecycle", kwargs={"dojo_id": self.dojo.id})
        self.client.force_login(self.owner)

    def _act(self, action):
        self.client.post(self.url, {"action": action})
        self.dojo.refresh_from_db()
        return self.dojo.status

    def test_full_cycle(self):
        self.assertEqual(self._act("launch"), Dojo.ACTIVE)
        self.assertEqual(self._act("go_dormant"), Dojo.DORMANT)
        self.assertEqual(self._act("restart"), Dojo.ACTIVE)
        self.assertEqual(self._act("archive"), Dojo.ARCHIVED)
        self.assertEqual(self._act("reopen"), Dojo.DRAFT)

    def test_invalid_transition_is_refused(self):
        self.assertEqual(self._act("restart"), Dojo.DRAFT)
        self.assertEqual(self._act("archive"), Dojo.DRAFT)

    def test_dormant_and_archive_blocked_by_active_events(self):
        self._act("launch")
        Event.objects.create(
            name="Upcoming",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        self.assertEqual(self._act("go_dormant"), Dojo.ACTIVE)
        self.assertEqual(self._act("archive"), Dojo.ACTIVE)

    def test_closed_or_past_events_do_not_block(self):
        self._act("launch")
        Event.objects.create(
            name="Closed",
            dojo=self.dojo,
            status=Event.CLOSED,
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        Event.objects.create(
            name="Past",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time="2020-01-01T10:00:00Z",
            end_time="2020-01-01T12:00:00Z",
            places=10,
        )
        self.assertEqual(self._act("go_dormant"), Dojo.DORMANT)

    def test_going_dormant_auto_declines_pending_requests(self):
        self._act("launch")
        asking = add_member(self.dojo, make_mentor(username="a"), status=DojoMembership.REQUESTED)
        with patch("dojos.team.notify") as mock_notify:
            self._act("go_dormant")
        self.assertFalse(DojoMembership.objects.filter(id=asking.id).exists())
        self.assertIn(asking.user_id, {c.args[0].pk for c in mock_notify.call_args_list})

    def test_dormant_dojo_leaves_the_finder(self):
        self._act("launch")
        self.dojo.location = Point(3.72, 51.05, srid=4326)
        self.dojo.save(update_fields=["location"])
        cache.clear()
        self.assertIn(self.dojo, list(self.client.get(reverse("dojo_list")).context["dojos"]))

        self._act("go_dormant")

        # Saving the dojo clears the finder's cached default list (events/signals.py).
        self.assertNotIn(self.dojo, list(self.client.get(reverse("dojo_list")).context["dojos"]))


class DormancyNudgeTests(TestCase):
    def setUp(self):
        self.dojo = make_dojo("Ghent")

    def _event(self, days_from_now):
        start = timezone.now() + timedelta(days=days_from_now)
        return Event.objects.create(
            name="Session",
            dojo=self.dojo,
            start_time=start,
            end_time=start + timedelta(hours=2),
            places=10,
        )

    def test_nudged_after_half_a_year_without_events(self):
        self._event(-200)
        self.assertTrue(team.needs_dormancy_nudge(self.dojo))

    def test_not_nudged_with_an_upcoming_event(self):
        self._event(-200)
        self._event(10)
        self.assertFalse(team.needs_dormancy_nudge(self.dojo))

    def test_not_nudged_when_recent_or_never_held_an_event(self):
        self.assertFalse(team.needs_dormancy_nudge(self.dojo))
        self._event(-30)
        self.assertFalse(team.needs_dormancy_nudge(self.dojo))

    def test_dashboard_shows_the_banner(self):
        owner = make_champion(username="owner1")
        add_member(self.dojo, owner, DojoMembership.CHAMPION)
        self._event(-200)
        self.client.force_login(owner)
        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.id}))
        self.assertTrue(response.context["overview"].dormancy_nudge)
        self.assertContains(response, "No sessions have been planned for over six months")


class PathwayScopeTests(TestCase):
    """Pathways at three levels, each pre-filled from the one above: dojo
    ("provides") → event ("covers", public) → registration ("works on")."""

    def setUp(self):
        from pathways.models import Pathway

        self.scratch = Pathway.objects.create(name="Scratch")
        self.python = Pathway.objects.create(name="Python")
        self.web = Pathway.objects.create(name="Web")
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.dojo.pathways.set([self.scratch, self.python])
        self.client.force_login(self.owner)

    def _event(self, **fields):
        return Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
            **fields,
        )

    def test_new_event_preselects_the_dojos_pathways(self):
        response = self.client.get(reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual(set(response.context["form"].fields["pathways"].initial), {self.scratch.id, self.python.id})

    def test_existing_event_keeps_its_own_pathways(self):
        event = self._event()
        event.pathways.set([self.web])
        response = self.client.get(
            reverse("dojo_event_detail", kwargs={"dojo_id": self.dojo.id, "event_id": event.id})
        )
        self.assertEqual(list(response.context["form"]["pathways"].value()), [self.web.id])

    def test_settings_save_the_dojos_pathways(self):
        response = self.client.post(
            reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}),
            {"name": "Ghent", "pathways": [self.web.id], "template_icon": ""},
        )
        self.assertTrue(response.context["saved"], response.context["form"].errors)
        self.assertEqual(list(self.dojo.pathways.all()), [self.web])

    def test_signup_prefills_registration_pathways_from_the_event(self):
        event = self._event()
        event.pathways.set([self.scratch, self.web])
        parent = User.objects.create(username="parent")
        ninja = Ninja.objects.create(name="Mila")
        from accounts.models import Guardianship

        Guardianship.objects.create(guardian=parent, ninja=ninja)
        self.client.force_login(parent)

        self.client.post(reverse("event_signup", kwargs={"event_id": event.id}), {"child": [ninja.id]})

        registration = Registration.objects.get(event=event, ninja=ninja)
        self.assertEqual(set(registration.pathways.all()), {self.scratch, self.web})

    def test_team_narrows_what_a_ninja_works_on(self):
        event = self._event()
        registration = Registration.objects.create(
            event=event,
            ninja=Ninja.objects.create(name="Mila"),
            waiting_list=False,
            position=1,
        )
        registration.pathways.set([self.scratch, self.python])
        url = reverse(
            "dojo_event_registration_pathways",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": event.id,
                "registration_id": registration.id,
            },
        )

        # Any pathway may be picked — the event's are only the default.
        response = self.client.post(url, {"pathway": [self.web.id]}, HTTP_HX_REQUEST="true")

        self.assertTemplateUsed(response, "dojos/partials/_attendance_row.html")
        self.assertEqual(list(registration.pathways.all()), [self.web])

    def test_pathway_editing_needs_take_attendance_and_the_right_event(self):
        event = self._event()
        registration = Registration.objects.create(
            event=event,
            ninja=Ninja.objects.create(name="Mila"),
            waiting_list=False,
            position=1,
        )
        mentor = make_mentor(username="m1")
        add_member(self.dojo, mentor)
        url = reverse(
            "dojo_event_registration_pathways",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": event.id,
                "registration_id": registration.id,
            },
        )
        self.client.force_login(mentor)
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: frozenset()}):
            self.assertEqual(self.client.post(url, {"pathway": [self.web.id]}).status_code, 403)

        other_event = Event.objects.create(
            name="Other",
            dojo=make_dojo("Antwerp"),
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        wrong = reverse(
            "dojo_event_registration_pathways",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": other_event.id,
                "registration_id": registration.id,
            },
        )
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(wrong, {"pathway": [self.web.id]}).status_code, 404)
        self.assertFalse(registration.pathways.exists())

    def test_public_pages_show_pathways(self):
        event = self._event()
        event.pathways.set([self.web])
        self.client.logout()
        self.assertContains(
            self.client.get(reverse("event_detail", kwargs={"event_id": event.id})), "Pathways this session covers"
        )
        dojo_page = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": self.dojo.id}))
        self.assertContains(dojo_page, "Scratch")
        self.assertContains(dojo_page, "Python")


class AwardBeltViewTests(TestCase):
    """Awarding a belt from the attendance list (AWARD_BELTS), and milestone
    badges following attendance marks."""

    def setUp(self):
        from events.models import Badge, Belt

        self.white = Belt.objects.create(level=1, name="White belt")
        self.yellow = Belt.objects.create(level=2, name="Yellow belt")
        self.band = Badge.objects.create(name="White Band", kind=Badge.MILESTONE, threshold=1)
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        self.ninja = Ninja.objects.create(name="Mila")
        self.registration = Registration.objects.create(
            event=self.event, ninja=self.ninja, waiting_list=False, position=1
        )
        self.url = reverse(
            "dojo_event_award_belt",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": self.event.id,
                "registration_id": self.registration.id,
            },
        )
        self.client.force_login(self.owner)

    def test_awards_the_belt_and_rerenders_the_row(self):
        response = self.client.post(self.url, {"belt": self.white.id, "note": "Built a game"}, HTTP_HX_REQUEST="true")

        self.assertTemplateUsed(response, "dojos/partials/_attendance_row.html")
        award = self.ninja.belts.get()
        self.assertEqual((award.belt, award.awarded_by, award.note), (self.white, self.owner, "Built a game"))
        self.assertEqual(award.awarded_as_membership, self.dojo.champion_membership)
        # The row now offers only the belts above it.
        self.assertContains(response, "Yellow belt")
        self.assertNotContains(response, f'<option value="{self.white.id}">')

    def test_a_lower_belt_is_refused_with_a_message(self):
        self.client.post(self.url, {"belt": self.yellow.id}, HTTP_HX_REQUEST="true")
        response = self.client.post(self.url, {"belt": self.white.id}, HTTP_HX_REQUEST="true")

        self.assertEqual(
            response.context["belt_forms"][self.ninja.id].errors["belt"],
            ["Mila already has the Yellow belt (or higher)."],
        )
        self.assertContains(response, "Mila already has the Yellow belt (or higher).")
        self.assertEqual(self.ninja.belts.count(), 1)

    def test_needs_award_belts_and_the_right_event(self):
        mentor = make_mentor(username="m1")
        add_member(self.dojo, mentor)
        self.client.force_login(mentor)
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: frozenset({access.TAKE_ATTENDANCE})}):
            self.assertEqual(self.client.post(self.url, {"belt": self.white.id}).status_code, 403)
            page = self.client.get(
                reverse("dojo_event_attendance", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})
            )
            self.assertNotContains(page, "Award belt")

        other_event = Event.objects.create(
            name="Other",
            dojo=make_dojo("Antwerp"),
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        wrong = reverse(
            "dojo_event_award_belt",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": other_event.id,
                "registration_id": self.registration.id,
            },
        )
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(wrong, {"belt": self.white.id}).status_code, 404)
        self.assertFalse(self.ninja.belts.exists())

    def test_marking_present_updates_milestone_badges(self):
        mark = reverse(
            "dojo_event_attendance_mark",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": self.event.id,
                "registration_id": self.registration.id,
            },
        )
        self.client.post(mark, {"attended": "present"})
        self.assertIsNotNone(self.ninja.badges.get(badge=self.band).earned_date)

    def test_mark_all_present_updates_milestone_badges(self):
        self.client.post(
            reverse("dojo_event_attendance_mark_all", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})
        )
        self.assertIsNotNone(self.ninja.badges.get(badge=self.band).earned_date)


class AwardBadgeViewTests(TestCase):
    """Awarding a one-off badge from the attendance list (AWARD_BADGES): the
    organisation defines badges, the dojo's champion and mentors award them."""

    def setUp(self):
        from events.models import Badge

        self.maker = Badge.objects.create(name="Game Maker", criteria="Build a playable game.")
        self.explorer = Badge.objects.create(name="Code Explorer")
        self.band = Badge.objects.create(name="White Band", kind=Badge.MILESTONE, threshold=1)
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.mentor = make_mentor(username="m1")
        add_member(self.dojo, self.mentor)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        self.ninja = Ninja.objects.create(name="Mila")
        self.registration = Registration.objects.create(
            event=self.event, ninja=self.ninja, waiting_list=False, position=1
        )
        self.url = reverse(
            "dojo_event_award_badge",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": self.event.id,
                "registration_id": self.registration.id,
            },
        )
        self.page = reverse("dojo_event_attendance", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def test_champion_and_mentor_can_award(self):
        for user, badge in ((self.owner, self.maker), (self.mentor, self.explorer)):
            self.client.force_login(user)
            self.assertContains(self.client.get(self.page), "Award badge")
            response = self.client.post(self.url, {"badge": badge.id, "note": "Well done"}, HTTP_HX_REQUEST="true")
            self.assertTemplateUsed(response, "dojos/partials/_attendance_row.html")
            award = self.ninja.badges.get(badge=badge)
            self.assertEqual((award.awarded_by, award.note), (user, "Well done"))
            self.assertIsNotNone(award.earned_date)
        # Both one-offs earned: nothing left to award, and milestones are never offered.
        self.assertNotContains(self.client.get(self.page), "Award badge")

    def test_only_one_offs_not_yet_earned_are_offered(self):
        self.client.force_login(self.owner)
        self.client.post(self.url, {"badge": self.maker.id}, HTTP_HX_REQUEST="true")
        response = self.client.get(self.page)
        self.assertContains(response, f'<option value="{self.explorer.id}"')
        self.assertNotContains(response, f'<option value="{self.maker.id}"')
        self.assertNotContains(response, f'<option value="{self.band.id}"')

    def test_a_badge_restricted_to_other_dojos_is_not_offered(self):
        other_dojo = make_dojo("Antwerp", champion=make_champion(username="elsewhere"))
        self.explorer.dojos.set([other_dojo])
        self.client.force_login(self.owner)
        response = self.client.get(self.page)
        self.assertContains(response, f'<option value="{self.maker.id}"')
        self.assertNotContains(response, f'<option value="{self.explorer.id}"')
        # Still not this dojo's to award, even if someone tries the POST directly.
        response = self.client.post(self.url, {"badge": self.explorer.id}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Ghent can&#x27;t award the Code Explorer badge.")
        self.assertFalse(self.ninja.badges.filter(badge=self.explorer).exists())

    def test_a_refused_award_shows_the_message_in_the_row(self):
        self.client.force_login(self.owner)
        response = self.client.post(self.url, {"badge": self.band.id}, HTTP_HX_REQUEST="true")
        self.assertEqual(
            response.context["badge_forms"][self.ninja.id].errors["badge"],
            ["Milestones are awarded automatically when attendance is marked."],
        )
        self.assertContains(response, "Milestones are awarded automatically when attendance is marked.")
        self.assertFalse(self.ninja.badges.exists())

    def test_no_badge_picked_is_refused(self):
        self.client.force_login(self.owner)
        response = self.client.post(self.url, {"badge": ""}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.context["badge_forms"][self.ninja.id].errors["badge"], ["Pick a badge to award."])
        self.assertFalse(self.ninja.badges.exists())

    def test_the_criteria_are_the_options_tooltip(self):
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.page), 'title="Build a playable game."')

    def test_needs_award_badges_and_the_right_event(self):
        self.client.force_login(self.mentor)
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: frozenset({access.TAKE_ATTENDANCE})}):
            self.assertEqual(self.client.post(self.url, {"badge": self.maker.id}).status_code, 403)
            self.assertNotContains(self.client.get(self.page), "Award badge")

        outsider = make_champion(username="outsider")
        make_dojo("Antwerp", champion=outsider)
        self.client.force_login(outsider)
        self.assertEqual(self.client.post(self.url, {"badge": self.maker.id}).status_code, 404)

        other_event = Event.objects.create(
            name="Other",
            dojo=make_dojo("Leuven"),
            start_time="2099-01-01T10:00:00Z",
            end_time="2099-01-01T12:00:00Z",
            places=10,
        )
        wrong = reverse(
            "dojo_event_award_badge",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": other_event.id,
                "registration_id": self.registration.id,
            },
        )
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(wrong, {"badge": self.maker.id}).status_code, 404)
        self.assertFalse(self.ninja.badges.exists())


class DojoUpdatesTests(TestCase):
    """The admin "Updates" page (dojo_updates / dojo_update_delete) and the
    public page's "From this dojo" list."""

    def setUp(self):
        from content.models import Announcement

        self.Announcement = Announcement
        self.champion = make_champion(username="champ")
        self.dojo = make_dojo("Ghent", champion=self.champion)
        self.url = reverse("dojo_updates", kwargs={"dojo_id": self.dojo.id})

    def _post(self, text):
        return self.client.post(self.url, {"text": text})

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_account_without_a_role_gets_404(self):
        self.client.force_login(make_mentor(username="outsider"))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self._post("Hi").status_code, 404)

    def test_champion_sees_page_and_posts_an_update_dated_today(self):
        self.client.force_login(self.champion)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dojos/dojo_updates.html")

        response = self._post("  We've moved to the big room.  ")

        self.assertRedirects(response, self.url)
        update = self.Announcement.objects.get(dojo=self.dojo)
        self.assertEqual(update.text, "We've moved to the big room.")
        self.assertEqual(update.date, timezone.localdate())

    def test_mentor_can_post(self):
        mentor = make_mentor(username="mentor")
        add_member(self.dojo, mentor)
        self.client.force_login(mentor)
        self._post("Looking for a Python mentor.")
        self.assertTrue(self.Announcement.objects.filter(dojo=self.dojo).exists())

    def test_empty_or_too_long_text_is_rejected(self):
        self.client.force_login(self.champion)
        for text in ["   ", "x" * 501]:
            response = self._post(text)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
        self.assertFalse(self.Announcement.objects.exists())

    def test_delete_only_within_own_dojo(self):
        own = self.Announcement.objects.create(dojo=self.dojo, date=date(2026, 1, 1), text="Mine")
        other_dojo = make_dojo("Antwerp", champion=make_champion(username="other"))
        other = self.Announcement.objects.create(dojo=other_dojo, date=date(2026, 1, 1), text="Theirs")
        self.client.force_login(self.champion)

        response = self.client.post(
            reverse("dojo_update_delete", kwargs={"dojo_id": self.dojo.id, "announcement_id": other.id})
        )
        self.assertEqual(response.status_code, 404)
        self.client.post(reverse("dojo_update_delete", kwargs={"dojo_id": self.dojo.id, "announcement_id": own.id}))

        self.assertEqual(list(self.Announcement.objects.values_list("text", flat=True)), ["Theirs"])

    def test_public_page_shows_the_five_newest(self):
        for day in range(1, 8):
            self.Announcement.objects.create(dojo=self.dojo, date=date(2026, 1, day), text=f"Update {day}")

        response = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": self.dojo.id}))

        self.assertContains(response, "From this dojo")
        self.assertEqual([a.text for a in response.context["announcements"]], [f"Update {d}" for d in range(7, 2, -1)])
        self.assertNotContains(response, "Update 2")

    def test_public_page_hides_the_section_without_updates(self):
        response = self.client.get(reverse("dojo_detail", kwargs={"dojo_id": self.dojo.id}))
        self.assertNotContains(response, "From this dojo")


class OrganisationDojoTests(TestCase):
    """An organisation dojo (Dojo.kind, DATA_MODEL.md §12) runs events like
    any dojo but is never listed itself."""

    def setUp(self):
        self.champion = make_champion(username="org-champion")
        self.org = make_dojo("CoderDojo Belgium", champion=self.champion, kind=Dojo.ORGANISATION)
        self.dojo = make_dojo("Ghent", location=Point(3.72, 51.05, srid=4326))

    def test_public_excludes_organisation_dojos(self):
        self.assertEqual(list(Dojo.objects.public()), [self.dojo])
        self.assertFalse(self.org.is_public)
        self.assertTrue(self.org.is_organisation)

    def test_no_public_dojo_pages(self):
        for name in ("dojo_detail", "dojo_team"):
            self.assertEqual(self.client.get(reverse(name, kwargs={"dojo_id": self.org.id})).status_code, 404)

    def test_its_events_are_public(self):
        event = Event.objects.create(
            name="Coolest Projects",
            dojo=self.org,
            status=Event.OPEN,
            places=0,
            start_time=timezone.now() + timedelta(days=30),
            end_time=timezone.now() + timedelta(days=30, hours=6),
        )
        self.assertIn(event, Event.objects.visible())

    def test_its_team_still_has_the_admin_area(self):
        self.client.force_login(self.champion)
        response = self.client.get(reverse("dojo_manage", kwargs={"dojo_id": self.org.id}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "View public page")

    def test_never_nudged_to_go_dormant(self):
        Event.objects.create(
            name="Long ago",
            dojo=self.org,
            status=Event.CLOSED,
            places=10,
            start_time=timezone.now() - timedelta(days=400),
            end_time=timezone.now() - timedelta(days=400, hours=-2),
        )
        self.assertFalse(team.needs_dormancy_nudge(self.org))

    def test_mentors_cannot_ask_to_join(self):
        mentor = make_mentor(username="m")
        with self.assertRaises(team.TeamError):
            team.request_to_join(self.org, mentor)


class OrganisationEventFormTests(TempMediaMixin, TestCase):
    """Only an organisation dojo's events can register on another website."""

    def setUp(self):
        super().setUp()
        self.champion = make_champion(username="org-champion")
        self.org = make_dojo("CoderDojo Belgium", champion=self.champion, kind=Dojo.ORGANISATION)
        self.client.force_login(self.champion)

    def _post(self, dojo, **overrides):
        data = {
            "name": "Coolest Projects",
            "event_date": "01/01/2030",
            "start_time": "10:00",
            "end_time": "17:00",
            "places": "",
            "template_image": "",
            **overrides,
        }
        return self.client.post(reverse("dojo_event_create", kwargs={"dojo_id": dojo.id}), data)

    def test_external_registration_without_places(self):
        response = self._post(self.org, external_registration_url="https://coolestprojects.be/")
        self.assertRedirects(response, reverse("dojo_event_list", kwargs={"dojo_id": self.org.id}))
        event = Event.objects.get(dojo=self.org)
        self.assertEqual(event.external_registration_url, "https://coolestprojects.be/")
        self.assertEqual(event.places, 0)

    def test_places_still_needed_without_an_external_link(self):
        response = self._post(self.org)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Event.objects.exists())

    def test_a_normal_dojo_has_no_external_registration(self):
        dojo = make_dojo("Ghent", champion=self.champion)
        response = self.client.get(reverse("dojo_event_create", kwargs={"dojo_id": dojo.id}))
        self.assertNotContains(response, "external_registration_url")
        self._post(dojo, places="20", external_registration_url="https://example.org/")
        self.assertEqual(Event.objects.get(dojo=dojo).external_registration_url, "")


class MembersPageTests(TestCase):
    """The Members page: children whose home dojo this is, and promoting one
    to youth mentor from there (the family is informed, not asked)."""

    def setUp(self):
        from io import StringIO

        from django.core.management import call_command

        from accounts.models import Guardianship

        call_command("load_mail_templates", stdout=StringIO())
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.other_dojo = make_dojo("Aalst")
        self.parent = User.objects.create(username="parent", email="parent@example.com")
        self.kid_login = User.objects.create(username="kid", email="kid@example.com", account_type=User.NINJA)
        self.kid = Ninja.objects.create(name="Emma", home_dojo=self.dojo, account=self.kid_login)
        Guardianship.objects.create(guardian=self.parent, ninja=self.kid)
        self.no_login = Ninja.objects.create(name="Bram", home_dojo=self.dojo)
        self.elsewhere = Ninja.objects.create(name="Visitor", home_dojo=self.other_dojo)
        self.url = reverse("dojo_members", kwargs={"dojo_id": self.dojo.id})

    def test_lists_home_dojo_children_only(self):
        self.client.force_login(self.owner)
        response = self.client.get(self.url)
        self.assertTemplateUsed(response, "dojos/dojo_members.html")
        self.assertEqual([row["ninja"] for row in response.context["rows"]], [self.no_login, self.kid])
        rows = {row["ninja"]: row for row in response.context["rows"]}
        self.assertTrue(rows[self.kid]["can_promote"])
        self.assertFalse(rows[self.no_login]["can_promote"])

    def test_404_for_anyone_not_on_the_team(self):
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_promote_from_members_page_comes_back_and_mails_the_family(self):
        from mailing.models import EmailMessage

        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("dojo_team_action", kwargs={"dojo_id": self.dojo.id}),
            {
                "action": "promote",
                "ninja_id": self.kid.id,
                "next": self.url,
            },
        )

        self.assertRedirects(response, self.url)
        self.assertTrue(
            self.dojo.memberships.active().filter(user=self.kid_login, role=DojoMembership.YOUTH_MENTOR).exists()
        )
        mails = EmailMessage.objects.filter(template_key="youth_mentor_promoted")
        self.assertEqual(set(mails.values_list("recipient", flat=True)), {"parent@example.com", "kid@example.com"})
        self.assertIn("Emma", mails.first().subject)
        rows = {row["ninja"]: row for row in self.client.get(self.url).context["rows"]}
        self.assertTrue(rows[self.kid]["is_youth_mentor"])

    def test_switched_off_login_cannot_be_promoted(self):
        self.kid_login.is_active = False
        self.kid_login.save()
        self.client.force_login(self.owner)
        rows = {row["ninja"]: row for row in self.client.get(self.url).context["rows"]}
        self.assertFalse(rows[self.kid]["can_promote"])
        with self.assertRaises(team.TeamError):
            team.promote_youth_mentor(self.dojo, self.kid_login, by_membership=self.dojo.champion_membership)


class TeamAttendanceTests(TestCase):
    """The session's team is on the attendance list too (who was there:
    insurance), marked like the ninjas."""

    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.mentor = add_member(self.dojo, make_mentor(username="m1"))
        self.not_on_session = add_member(self.dojo, make_mentor(username="m2"))
        now = timezone.now()
        self.event = Event.objects.create(
            name="Scratch",
            dojo=self.dojo,
            status=Event.OPEN,
            places=5,
            start_time=now + timedelta(days=1),
            end_time=now + timedelta(days=1, hours=2),
        )
        self.event.team.set([self.dojo.champion_membership, self.mentor])
        self.client.force_login(self.owner)

    def _url(self, name, **kwargs):
        return reverse(name, kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id, **kwargs})

    def test_team_is_listed_on_the_attendance_page(self):
        response = self.client.get(self._url("dojo_event_attendance"))
        members = [row["membership"] for row in response.context["team_rows"]]
        self.assertEqual(set(members), {self.dojo.champion_membership, self.mentor})
        self.assertContains(response, "Session team")

    def test_mark_a_team_member(self):
        from events.models import TeamAttendance

        url = self._url("dojo_event_team_attendance_mark", membership_id=self.mentor.id)
        response = self.client.post(url, {"attended": "present"}, HTTP_HX_REQUEST="true")
        self.assertTemplateUsed(response, "dojos/partials/_attendance_team_row.html")
        mark = TeamAttendance.objects.get(event=self.event, membership=self.mentor)
        self.assertEqual((mark.attended, mark.marked_by), (True, self.owner))

        self.client.post(url, {"attended": "none"})
        mark.refresh_from_db()
        self.assertIsNone(mark.attended)

    def test_only_the_sessions_team_can_be_marked(self):
        url = self._url("dojo_event_team_attendance_mark", membership_id=self.not_on_session.id)
        self.assertEqual(self.client.post(url, {"attended": "present"}).status_code, 404)

    def test_mark_all_includes_the_team(self):
        from events.models import TeamAttendance

        self.client.post(self._url("dojo_event_attendance_mark_all"))
        self.assertEqual(TeamAttendance.objects.filter(event=self.event, attended=True).count(), 2)

    def test_visiting_ninja_is_labelled(self):
        visitor = Ninja.objects.create(name="Visitor", home_dojo=make_dojo("Aalst"))
        Registration.objects.create(event=self.event, ninja=visitor, position=1, waiting_list=False)
        response = self.client.get(self._url("dojo_event_attendance"))
        self.assertContains(response, "Visiting")


class DojoLanguagesTests(TempMediaMixin, TestCase):
    """A dojo's languages (core.content_languages, DATA_MODEL.md §19): the
    languages its sessions are given in and its texts are written in."""

    def setUp(self):
        super().setUp()
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo(
            "Brussels", champion=self.owner, address="Rue Haute 1, Brussels", description="Een gezellige codeerclub."
        )
        self.client.force_login(self.owner)

    def _post(self, **extra):
        data = {
            "name": "CoderDojo Brussels",
            "tagline": "",
            "description": "Een gezellige codeerclub.",
            "schedule_description": "",
            "min_age": "",
            "max_age": "",
            "email": "",
            "phone": "",
            "municipality": "",
            "address": "Rue Haute 1, Brussels",
            "visit_notes": "",
        }
        data.update(extra)
        return self.client.post(reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}), data)

    def test_settings_save_languages_main_first(self):
        self._post(languages=["nl-be", "fr-be"], main_language="fr-be")
        self.dojo.refresh_from_db()
        self.assertEqual(self.dojo.languages, ["fr-be", "nl-be"])

    def test_main_language_is_always_included(self):
        self._post(languages=["en-us"], main_language="nl-be")
        self.dojo.refresh_from_db()
        self.assertEqual(self.dojo.languages, ["nl-be", "en-us"])

    def test_a_post_without_languages_keeps_them(self):
        self.dojo.languages = ["fr-be"]
        self.dojo.save()
        self._post()
        self.dojo.refresh_from_db()
        self.assertEqual(self.dojo.languages, ["fr-be"])

    def test_other_language_texts_are_edited_and_shown(self):
        self.dojo.languages = ["nl-be", "fr-be"]
        self.dojo.save()
        page = self.client.get(reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}))
        self.assertEqual([g["code"] for g in page.context["form"].translation_groups], ["fr-be"])

        self._post(
            languages=["nl-be", "fr-be"], main_language="nl-be", **{"tr__fr-be__description": "Un club de code sympa."}
        )
        self.dojo.refresh_from_db()
        self.assertEqual(self.dojo.translation_for("fr-be", "description"), "Un club de code sympa.")

        self.client.logout()
        french = self.client.get(
            reverse("dojo_detail", kwargs={"dojo_id": self.dojo.id}), HTTP_ACCEPT_LANGUAGE="fr-be"
        )
        self.assertContains(french, "Un club de code sympa.")
        self.assertContains(french, "Sessions en néerlandais, français")
        english = self.client.get(
            reverse("dojo_detail", kwargs={"dojo_id": self.dojo.id}), HTTP_ACCEPT_LANGUAGE="en-us"
        )
        self.assertContains(english, "Een gezellige codeerclub.")
        self.assertContains(english, "Only in Dutch")

    def test_finder_filters_on_language(self):
        french_dojo = make_dojo("Liège", languages=["fr-be"])
        self.dojo.languages = ["nl-be"]
        self.dojo.save()
        response = self.client.get(reverse("dojo_list"), {"language": "fr-be"})
        names = [d.name for d in response.context["dojos"]]
        self.assertIn(french_dojo.name, names)
        self.assertNotIn(self.dojo.name, names)

    def test_new_dojo_starts_in_the_champions_language(self):
        self.owner.preferred_language = "fr-be"
        self.owner.save()
        self.client.post(reverse("dojo_create"), {"name": "CoderDojo Namur", "address": "", "email": ""})
        self.assertEqual(Dojo.objects.get(name="CoderDojo Namur").languages, ["fr-be"])

    def test_update_in_other_languages(self):
        self.dojo.languages = ["nl-be", "fr-be"]
        self.dojo.save()
        self.client.post(
            reverse("dojo_updates", kwargs={"dojo_id": self.dojo.id}),
            {"text": "Nieuwe zaal.", "tr__fr-be__text": "Nouvelle salle."},
        )
        announcement = self.dojo.announcements.get()
        self.assertEqual(
            (announcement.text, announcement.translation_for("fr-be", "text")), ("Nieuwe zaal.", "Nouvelle salle.")
        )

    def test_region_languages(self):
        from geo.models import AdministrativeBoundary

        from .languages import region_languages

        liege = AdministrativeBoundary.objects.create(
            name="Province de Liège",
            kind=AdministrativeBoundary.PROVINCE,
            boundary=MultiPolygon(Polygon(((5, 50), (6, 50), (6, 51), (5, 50)))),
        )
        self.assertEqual(region_languages(make_dojo("Liège", province=liege)), ["fr-be"])
        self.assertEqual(region_languages(make_dojo("Nowhere")), ["nl-be"])


class HealthNotesOnAttendanceTests(TestCase):
    """A child's allergies or notes (Ninja.allergies_notes, health data) are
    shown to the dojo's champion only, on the attendance list of a session
    the child has a confirmed place at (dojos.access.VIEW_HEALTH_NOTES)."""

    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.mentor = make_mentor(username="mentor1")
        add_member(self.dojo, self.mentor)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time="2030-01-01T10:00:00Z",
            end_time="2030-01-01T12:00:00Z",
            places=10,
        )
        self.zoe = Registration.objects.create(
            event=self.event,
            ninja=Ninja.objects.create(name="Zoe", allergies_notes="Peanut allergy"),
            waiting_list=False,
            position=1,
        )
        Registration.objects.create(
            event=self.event,
            ninja=Ninja.objects.create(name="Wait", allergies_notes="Lactose intolerant"),
            waiting_list=True,
            position=2,
        )
        self.url = reverse("dojo_event_attendance", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def test_only_the_champion_has_the_capability(self):
        self.assertIn(access.VIEW_HEALTH_NOTES, access.ROLE_CAPABILITIES[access.CHAMPION])
        self.assertNotIn(access.VIEW_HEALTH_NOTES, access.ROLE_CAPABILITIES[access.MENTOR])

    def test_champion_sees_the_notes_of_children_with_a_place(self):
        self.client.force_login(self.owner)
        response = self.client.get(self.url)
        self.assertContains(response, "Peanut allergy")
        # The waiting list isn't on the attendance list, so neither are its notes.
        self.assertNotContains(response, "Lactose intolerant")

    def test_champion_still_sees_them_after_marking_the_row(self):
        self.client.force_login(self.owner)
        url = reverse(
            "dojo_event_attendance_mark",
            kwargs={
                "dojo_id": self.dojo.id,
                "event_id": self.event.id,
                "registration_id": self.zoe.id,
            },
        )
        response = self.client.post(url, {"attended": "present"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Peanut allergy")

    def test_champion_sees_them_on_the_attendance_page(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("dojo_attendance", kwargs={"dojo_id": self.dojo.id}))
        self.assertContains(response, "Peanut allergy")

    def test_mentor_does_not_see_them(self):
        self.client.force_login(self.mentor)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Zoe")
        self.assertNotContains(response, "Peanut allergy")

    def test_nothing_shown_without_notes(self):
        self.zoe.ninja.allergies_notes = ""
        self.zoe.ninja.save()
        self.client.force_login(self.owner)
        self.assertNotContains(self.client.get(self.url), "cd-attendance__health")


def _query_difference(before, after):
    """The queries only one of two captures ran, numbers left out, for a
    failure message (it found django-silk recording the test's requests)."""

    def count(capture):
        return Counter(re.sub(r"\b\d+\b", "N", query["sql"]) for query in capture.captured_queries)

    first, second = count(before), count(after)
    return f"Only in the first: {dict(first - second)}\nOnly in the second: {dict(second - first)}"


class DojoEventQuestionsTests(TestCase):
    """The event page's Sign-up questions card (DATA_MODEL.md §29) and the
    answers on the attendance list."""

    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=timezone.make_aware(datetime(2030, 1, 1, 10, 0)),
            end_time=timezone.make_aware(datetime(2030, 1, 1, 12, 0)),
            places=10,
        )
        self.client.force_login(self.owner)

    def _kw(self, **extra):
        return {"dojo_id": self.dojo.id, "event_id": self.event.id, **extra}

    def _add(self, text, htmx=True):
        headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
        return self.client.post(
            reverse("dojo_event_question_add", kwargs=self._kw()), {"new-question-text": text}, **headers
        )

    def test_the_card_shows_on_the_event_page(self):
        response = self.client.get(reverse("dojo_event_detail", kwargs=self._kw()))
        self.assertContains(response, 'id="event-questions"')
        self.assertContains(response, "Add a question")

    def test_adding_a_question_with_htmx_returns_the_card(self):
        response = self._add("Will your child bring their own laptop?")
        self.assertTemplateUsed(response, "dojos/partials/_questions_card.html")
        self.assertEqual(
            list(self.event.questions.values_list("text", flat=True)), ["Will your child bring their own laptop?"]
        )
        self.assertContains(response, "Will your child bring their own laptop?")

    def test_without_javascript_it_goes_back_to_the_event_page(self):
        response = self._add("Own laptop?", htmx=False)
        self.assertRedirects(
            response,
            reverse("dojo_event_detail", kwargs=self._kw()) + "#event-questions",
            fetch_redirect_response=False,
        )

    def test_a_sixth_question_is_refused_on_the_form(self):
        for n in range(5):
            self.event.questions.create(text=f"Q{n}?", position=n)
        response = self._add("One too many?")
        self.assertEqual(self.event.questions.count(), 5)
        self.assertContains(response, "At most 5")

    def test_editing_moving_and_removing(self):
        first = self.event.questions.create(text="First?", position=1)
        second = self.event.questions.create(text="Second?", position=2)
        self.client.post(
            reverse("dojo_event_question_edit", kwargs=self._kw(question_id=first.id)),
            {f"question-{first.id}-text": "First, reworded?"},
        )
        first.refresh_from_db()
        self.assertEqual(first.text, "First, reworded?")
        self.client.post(
            reverse("dojo_event_question_move", kwargs=self._kw(question_id=second.id)), {"direction": "up"}
        )
        self.assertEqual(list(self.event.questions.values_list("text", flat=True)), ["Second?", "First, reworded?"])
        self.client.post(reverse("dojo_event_question_remove", kwargs=self._kw(question_id=second.id)))
        self.assertEqual(list(self.event.questions.values_list("text", flat=True)), ["First, reworded?"])

    def test_another_dojos_question_or_event_is_a_404(self):
        other = make_dojo("Antwerp", champion=make_champion(username="owner2"))
        other_event = Event.objects.create(
            name="Other", dojo=other, places=5, start_time=self.event.start_time, end_time=self.event.end_time
        )
        foreign = other_event.questions.create(text="Theirs?")
        response = self.client.post(reverse("dojo_event_question_remove", kwargs=self._kw(question_id=foreign.id)))
        self.assertEqual(response.status_code, 404)
        response = self.client.post(
            reverse("dojo_event_question_add", kwargs={"dojo_id": self.dojo.id, "event_id": other_event.id}),
            {"new-question-text": "Sneaky?"},
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(other_event.questions.filter(pk=foreign.pk).exists())

    def test_someone_outside_the_team_gets_a_404(self):
        self.client.force_login(make_champion(username="stranger"))
        self.assertEqual(self._add("Own laptop?").status_code, 404)
        self.assertFalse(self.event.questions.exists())

    def test_a_mentor_without_manage_events_gets_a_403(self):
        helper = make_mentor(username="helper1")
        add_member(self.dojo, helper)
        self.client.force_login(helper)
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: frozenset()}):
            self.assertEqual(self._add("Own laptop?").status_code, 403)
        self.assertFalse(self.event.questions.exists())

    def test_a_session_that_registers_elsewhere_has_no_card(self):
        self.event.external_registration_url = "https://example.com/"
        self.event.save()
        response = self.client.get(reverse("dojo_event_detail", kwargs=self._kw()))
        self.assertNotContains(response, 'id="event-questions"')

    def test_a_new_event_starts_with_the_dojos_default_questions(self):
        self.dojo.default_questions.create(text="Own laptop?")
        self.event.questions.create(text="Not copied?")
        response = self.client.post(
            reverse("dojo_event_create", kwargs={"dojo_id": self.dojo.id}),
            {
                "name": "Next session",
                "event_date": "02/02/2030",
                "start_time": "14:00",
                "end_time": "16:30",
                "places": "25",
                "venue_name": "",
                "template_image": "",
                "description": "",
                "min_age": "",
                "max_age": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        new = Event.objects.get(name="Next session")
        self.assertEqual(list(new.questions.values_list("text", flat=True)), ["Own laptop?"])

    def test_the_attendance_list_shows_answers_and_totals(self):
        laptop = self.event.questions.create(text="Own laptop?", position=1)
        lunch = self.event.questions.create(text="Lunch?", position=2)
        emma = Registration.objects.create(
            event=self.event, ninja=Ninja.objects.create(name="Emma"), waiting_list=False, position=1
        )
        lars = Registration.objects.create(
            event=self.event, ninja=Ninja.objects.create(name="Lars"), waiting_list=False, position=2
        )
        emma.answers.create(question=laptop, answer=True)
        emma.answers.create(question=lunch, answer=False)
        lars.answers.create(question=laptop, answer=False)  # Lunch was added after Lars signed up.
        response = self.client.get(reverse("dojo_event_attendance", kwargs=self._kw()))
        self.assertEqual(
            response.context["answers_by_registration"],
            {emma.id: {laptop.id: True, lunch.id: False}, lars.id: {laptop.id: False}},
        )
        self.assertContains(response, "Not asked", count=1)
        self.assertContains(response, "1 yes · 1 no")
        self.assertContains(response, "0 yes · 1 no")

    def test_the_answers_add_no_query_per_row(self):
        laptop = self.event.questions.create(text="Own laptop?")
        url = reverse("dojo_event_attendance", kwargs=self._kw())

        def add_child(n):
            registration = Registration.objects.create(
                event=self.event, ninja=Ninja.objects.create(name=f"Kid {n}"), waiting_list=False, position=n
            )
            registration.answers.create(question=laptop, answer=bool(n % 2))

        add_child(1)
        self.client.get(url)  # warm the caches
        with CaptureQueriesContext(connection) as one:
            self.client.get(url)
        for n in range(2, 6):
            add_child(n)
        with CaptureQueriesContext(connection) as five:
            self.client.get(url)
        self.assertEqual(len(five.captured_queries), len(one.captured_queries), _query_difference(one, five))


class DojoDefaultQuestionsTests(TestCase):
    """The dojo's default sign-up questions on its Settings page (DATA_MODEL.md §29)."""

    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.client.force_login(self.owner)

    def _add(self, text, **headers):
        return self.client.post(
            reverse("dojo_default_question_add", kwargs={"dojo_id": self.dojo.id}),
            {"new-question-text": text},
            **headers,
        )

    def test_the_card_is_on_the_settings_page(self):
        response = self.client.get(reverse("dojo_manage", kwargs={"dojo_id": self.dojo.id}))
        self.assertContains(response, 'id="default-questions"')
        self.assertContains(response, "Default sign-up questions")

    def test_adding_editing_moving_and_removing(self):
        response = self._add("Own laptop?", HTTP_HX_REQUEST="true")
        self.assertTemplateUsed(response, "dojos/partials/_questions_card.html")
        self._add("Lunch?")
        laptop, lunch = self.dojo.default_questions.all()
        kw = {"dojo_id": self.dojo.id}
        self.client.post(
            reverse("dojo_default_question_edit", kwargs={**kw, "question_id": laptop.id}),
            {f"question-{laptop.id}-text": "Bringing your own laptop?"},
        )
        self.client.post(
            reverse("dojo_default_question_move", kwargs={**kw, "question_id": lunch.id}), {"direction": "up"}
        )
        self.assertEqual(
            list(self.dojo.default_questions.values_list("text", flat=True)), ["Lunch?", "Bringing your own laptop?"]
        )
        response = self.client.post(reverse("dojo_default_question_remove", kwargs={**kw, "question_id": lunch.id}))
        self.assertRedirects(
            response, reverse("dojo_manage", kwargs=kw) + "#default-questions", fetch_redirect_response=False
        )
        self.assertEqual(
            list(self.dojo.default_questions.values_list("text", flat=True)), ["Bringing your own laptop?"]
        )

    def test_the_maximum_applies_and_shows_without_javascript(self):
        with self.settings(SIGNUP_QUESTIONS_MAX=1):
            self._add("Own laptop?")
            response = self._add("Lunch?", follow=True)
        self.assertEqual(self.dojo.default_questions.count(), 1)
        self.assertContains(response, "At most 1")

    def test_another_dojos_question_is_a_404(self):
        other = make_dojo("Antwerp", champion=make_champion(username="owner2"))
        foreign = other.default_questions.create(text="Theirs?")
        url = reverse("dojo_default_question_remove", kwargs={"dojo_id": self.dojo.id, "question_id": foreign.id})
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(make_champion(username="stranger"))
        self.assertEqual(self._add("Sneaky?").status_code, 404)
        self.assertTrue(other.default_questions.exists())
        self.assertFalse(self.dojo.default_questions.exists())

    def test_a_mentor_without_edit_settings_gets_a_403(self):
        helper = make_mentor(username="helper1")
        add_member(self.dojo, helper)
        self.client.force_login(helper)
        with patch.dict(access.ROLE_CAPABILITIES, {access.MENTOR: frozenset()}):
            self.assertEqual(self._add("Own laptop?").status_code, 403)
        self.assertFalse(self.dojo.default_questions.exists())


class TeamCorrectsAnswersTests(TestCase):
    """The attendance list's Answers form (events.questions.correct_answer)."""

    def setUp(self):
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=timezone.now() - timedelta(minutes=30),
            end_time=timezone.now() + timedelta(hours=1),
            places=10,
        )
        self.laptop = self.event.questions.create(text="Own laptop?", position=1)
        self.registration = Registration.objects.create(
            event=self.event, ninja=Ninja.objects.create(name="Emma"), waiting_list=False, position=1
        )
        self.registration.answers.create(question=self.laptop, answer=False)
        self.url = reverse(
            "dojo_event_registration_answers",
            kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id, "registration_id": self.registration.id},
        )
        self.client.force_login(self.owner)

    def test_correcting_an_answer_once_the_session_started(self):
        from auditlog.models import LogEntry

        response = self.client.post(self.url, {f"q-{self.laptop.id}": "yes"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        answer = self.registration.answers.get()
        self.assertTrue(answer.answer)
        self.assertEqual(LogEntry.objects.get_for_object(answer).latest("timestamp").actor, self.owner)
        # The row, and the totals out-of-band.
        self.assertContains(response, f'id="attendance-row-{self.registration.id}"')
        self.assertContains(response, 'hx-swap-oob="true"')
        self.assertContains(response, "1 yes · 0 no")

    def test_the_form_is_on_the_attendance_list(self):
        response = self.client.get(
            reverse("dojo_event_attendance", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})
        )
        self.assertContains(response, self.url)

    def test_someone_outside_the_team_gets_a_404(self):
        self.client.force_login(make_champion(username="stranger"))
        self.assertEqual(self.client.post(self.url, {f"q-{self.laptop.id}": "yes"}).status_code, 404)
        self.assertFalse(self.registration.answers.get().answer)


class DojoEventNotifyViewTests(TestCase):
    """The session page's Mail the families card and the compose page
    (dojos.views.notices, DATA_MODEL_NOTICES.md)."""

    def setUp(self):
        from io import StringIO

        from django.core.management import call_command

        from accounts.models import Guardianship

        call_command("load_mail_templates", stdout=StringIO())
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner, email="ghent@example.com")
        start = timezone.localtime(timezone.now() + timedelta(days=7)).replace(
            hour=14, minute=0, second=0, microsecond=0
        )
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=start,
            end_time=start + timedelta(hours=2),
            places=10,
            venue_name="Room 1",
        )
        self.parent = User.objects.create(username="parent", email="p@example.com")
        child = Ninja.objects.create(name="Emma")
        Guardianship.objects.create(guardian=self.parent, ninja=child)
        Registration.objects.create(event=self.event, ninja=child, waiting_list=False, position=1)
        self.url = reverse("dojo_event_notify", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})
        self.detail_url = reverse("dojo_event_detail", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def _edit(self, **overrides):
        data = {
            "name": "Session",
            "event_date": timezone.localtime(self.event.start_time).strftime("%d/%m/%Y"),
            "start_time": "14:00",
            "end_time": "16:00",
            "places": "10",
            "venue_name": "Room 1",
            "template_image": "",
            "description": "",
            "min_age": "",
            "max_age": "",
            "team": [],
        }
        data.update(overrides)
        return self.client.post(self.detail_url, data)

    def _post(self, **overrides):
        data = {"kind": "message", "audience": "both", "subject": "Laptops", "message": "Bring one.", "send": "1"}
        data.update(overrides)
        return self.client.post(self.url, {key: value for key, value in data.items() if value is not None})

    def test_a_mentor_can_send_and_nobody_else_sees_it(self):
        mentor = make_mentor(username="mentor1")
        add_member(self.dojo, mentor)
        self.client.force_login(mentor)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.client.force_login(make_champion(username="owner2"))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_sending_mails_the_families_and_goes_back_to_the_session(self):
        from events.models import SessionNotice
        from mailing.models import EmailMessage

        self.client.force_login(self.owner)
        response = self._post()
        self.assertRedirects(response, self.detail_url)
        notice = SessionNotice.objects.get()
        self.assertEqual(
            (notice.kind, notice.subject, notice.sent_by, notice.recipients), ("message", "Laptops", self.owner, 1)
        )
        self.assertTrue(
            EmailMessage.objects.filter(template_key="session_message", recipient="p@example.com").exists()
        )
        detail = self.client.get(self.detail_url)
        self.assertContains(detail, "Sent to the families")

    def test_preview_shows_the_mail_and_sends_nothing(self):
        from events.models import SessionNotice

        self.client.force_login(self.owner)
        response = self._post(send=None, preview="1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["preview"][0], "Session: Laptops")
        self.assertFalse(SessionNotice.objects.exists())

    def test_a_message_needs_a_subject_and_a_time_change_its_old_times(self):
        from events.models import SessionNotice

        self.client.force_login(self.owner)
        response = self._post(subject="")
        self.assertIn("subject", response.context["form"].errors)
        response = self._post(kind="time_changed", old_date="", old_start="", old_end="")
        self.assertIn("old_date", response.context["form"].errors)
        self.assertFalse(SessionNotice.objects.exists())

    def test_a_session_nobody_signed_up_for_has_nothing_to_mail(self):
        Registration.objects.all().delete()
        self.client.force_login(self.owner)
        self.assertRedirects(self.client.get(self.url), self.detail_url)
        self.assertContains(self.client.get(self.detail_url), "Nobody has signed up for this session yet")

    def test_saving_a_new_venue_offers_a_mail_about_it_until_it_is_sent(self):
        self.client.force_login(self.owner)
        response = self._edit(venue_name="Library", end_time="17:00")
        kinds = [kind for kind, _label in response.context["change_buttons"]]
        self.assertEqual(kinds, ["venue_changed", "time_changed"])
        token = response.context["change_token"]

        compose = self.client.get(f"{self.url}?kind=venue_changed&change={token}")
        self.assertEqual(compose.context["form"]["old_venue"].value(), "Room 1")
        response = self._post(kind="venue_changed", old_venue="Room 1", subject="", message="", change=token)
        self.assertRedirects(response, f"{self.detail_url}?change={token}")
        after = self.client.get(f"{self.detail_url}?change={token}")
        self.assertEqual([kind for kind, _label in after.context["change_buttons"]], ["time_changed"])

    def test_no_offer_for_a_draft_or_an_unchanged_save(self):
        self.client.force_login(self.owner)
        self.assertEqual(self._edit().context["change_buttons"], [])
        Event.objects.filter(pk=self.event.pk).update(status=Event.DRAFT)
        self.assertEqual(self._edit(venue_name="Library").context["change_buttons"], [])


class DojoEventCancelViewTests(TestCase):
    """The Cancel page (dojos.views.notices.dojo_event_cancel, DATA_MODEL_NOTICES.md)."""

    def setUp(self):
        from io import StringIO

        from django.core.management import call_command

        from accounts.models import Guardianship

        call_command("load_mail_templates", stdout=StringIO())
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner, email="ghent@example.com")
        start = timezone.now() + timedelta(days=7)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=start,
            end_time=start + timedelta(hours=2),
            places=10,
        )
        parent = User.objects.create(username="parent", email="p@example.com")
        child = Ninja.objects.create(name="Emma")
        Guardianship.objects.create(guardian=parent, ninja=child)
        Registration.objects.create(event=self.event, ninja=child, waiting_list=False, position=1)
        self.url = reverse("dojo_event_cancel", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})
        self.detail_url = reverse("dojo_event_detail", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def test_the_status_card_links_to_it_and_a_mentor_can_cancel(self):
        from mailing.models import EmailMessage

        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.detail_url), self.url)
        mentor = make_mentor(username="mentor1")
        add_member(self.dojo, mentor)
        self.client.force_login(mentor)
        self.assertContains(self.client.get(self.url), "That's 1 family account.")
        response = self.client.post(self.url, {"notify": "on", "message": "Sorry!"})
        self.assertRedirects(response, self.detail_url)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.CANCELLED)
        self.assertTrue(
            EmailMessage.objects.filter(template_key="session_cancelled", recipient="p@example.com").exists()
        )
        self.assertRedirects(self.client.get(self.url), self.detail_url)

    def test_unticked_it_cancels_without_mail(self):
        from mailing.models import EmailMessage

        self.client.force_login(self.owner)
        self.client.post(self.url, {"message": ""})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.CANCELLED)
        self.assertFalse(EmailMessage.objects.filter(template_key="session_cancelled").exists())

    def test_someone_off_the_team_gets_404_and_the_status_card_cannot_cancel(self):
        self.client.force_login(make_champion(username="owner2"))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(self.owner)
        set_status = reverse("dojo_event_set_status", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})
        self.client.post(set_status, {"status": "cancelled"})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.OPEN)


class DojoEventRegistrationsTests(TestCase):
    """The Registrations page and removing a place for the family
    (dojos.views.registrations)."""

    def setUp(self):
        from io import StringIO

        from django.core.management import call_command

        from accounts.models import Guardianship

        call_command("load_mail_templates", stdout=StringIO())
        self.owner = make_champion(username="owner1")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        start = timezone.now() + timedelta(days=7)
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=start,
            end_time=start + timedelta(hours=2),
            places=1,
        )
        self.parent = User.objects.create(
            username="parent", email="p@example.com", first_name="Ellen", last_name="Peeters"
        )
        self.waiting_parent = User.objects.create(username="parent2", email="w@example.com")
        self.emma = Ninja.objects.create(name="Emma", family_name="Peeters")
        self.lucas = Ninja.objects.create(name="Lucas", family_name="Janssens")
        Guardianship.objects.create(guardian=self.parent, ninja=self.emma)
        Guardianship.objects.create(guardian=self.waiting_parent, ninja=self.lucas)
        self.place = Registration.objects.create(event=self.event, ninja=self.emma, waiting_list=False, position=1)
        self.waiting = Registration.objects.create(event=self.event, ninja=self.lucas, waiting_list=True, position=2)
        kwargs = {"dojo_id": self.dojo.id, "event_id": self.event.id}
        self.url = reverse("dojo_event_registrations", kwargs=kwargs)
        self.remove_url = reverse(
            "dojo_event_registration_remove", kwargs={**kwargs, "registration_id": self.place.id}
        )

    def test_a_mentor_sees_places_waiting_list_and_guardians(self):
        mentor = make_mentor(username="mentor1")
        add_member(self.dojo, mentor)
        self.client.force_login(mentor)
        response = self.client.get(self.url)
        self.assertTemplateUsed(response, "dojos/dojo_event_registrations.html")
        self.assertEqual([r.ninja for r in response.context["places"]], [self.emma])
        self.assertEqual([r.ninja for r in response.context["waiting"]], [self.lucas])
        self.assertContains(response, "Emma Peeters")
        self.assertContains(response, "Ellen Peeters")
        self.assertContains(response, self.remove_url)

    def test_the_session_page_and_events_list_link_to_it(self):
        self.client.force_login(self.owner)
        detail = reverse("dojo_event_detail", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})
        self.assertContains(self.client.get(detail), self.url)
        self.assertContains(self.client.get(reverse("dojo_event_list", kwargs={"dojo_id": self.dojo.id})), self.url)

    def test_someone_off_the_team_gets_404(self):
        self.client.force_login(make_champion(username="owner2"))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.remove_url, {"tell_family": "on"}).status_code, 404)
        self.assertTrue(Registration.objects.filter(pk=self.place.pk).exists())

    def test_removing_a_place_moves_the_waiting_list_up_and_mails_both_families(self):
        from events.models import RegistrationCancellation
        from mailing.models import EmailMessage

        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.remove_url), "Cancel Emma Peeters")
        response = self.client.post(self.remove_url, {"tell_family": "on"})
        self.assertRedirects(response, self.url)
        self.assertFalse(Registration.objects.filter(pk=self.place.pk).exists())
        self.waiting.refresh_from_db()
        self.assertFalse(self.waiting.waiting_list)
        cancellation = RegistrationCancellation.objects.get(ninja=self.emma, event=self.event)
        self.assertEqual(cancellation.cancelled_by, self.owner)
        self.assertTrue(EmailMessage.objects.filter(template_key="place_removed", recipient="p@example.com").exists())
        self.assertTrue(
            EmailMessage.objects.filter(template_key="waitlist_promoted", recipient="w@example.com").exists()
        )
        # A second click (the place is gone) only goes back to the list.
        self.assertRedirects(self.client.post(self.remove_url, {"tell_family": "on"}), self.url)

    def test_unticked_the_family_gets_no_mail(self):
        from mailing.models import EmailMessage

        self.client.force_login(self.owner)
        remove_waiting = reverse(
            "dojo_event_registration_remove",
            kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id, "registration_id": self.waiting.id},
        )
        self.client.post(remove_waiting, {})
        self.assertFalse(Registration.objects.filter(pk=self.waiting.pk).exists())
        self.assertTrue(Registration.objects.filter(pk=self.place.pk).exists())
        self.assertFalse(EmailMessage.objects.filter(template_key="place_removed").exists())

    def test_a_session_that_ended_keeps_its_registrations(self):
        self.event.start_time = timezone.now() - timedelta(days=1, hours=2)
        self.event.end_time = timezone.now() - timedelta(days=1)
        self.event.save()
        self.client.force_login(self.owner)
        response = self.client.get(self.url)
        self.assertNotContains(response, self.remove_url)
        self.assertRedirects(self.client.post(self.remove_url, {"tell_family": "on"}), self.url)
        self.assertTrue(Registration.objects.filter(pk=self.place.pk).exists())

    def test_a_registration_of_another_session_is_not_found(self):
        start = timezone.now() + timedelta(days=14)
        other = Event.objects.create(
            name="Other",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=start,
            end_time=start + timedelta(hours=2),
            places=5,
        )
        url = reverse(
            "dojo_event_registration_remove",
            kwargs={"dojo_id": self.dojo.id, "event_id": other.id, "registration_id": self.place.id},
        )
        self.client.force_login(self.owner)
        self.client.post(url, {"tell_family": "on"})
        self.assertTrue(Registration.objects.filter(pk=self.place.pk).exists())


class DojoEventRegistrationsManualModeTests(DojoEventRegistrationsTests):
    """The Registrations page in a dojo whose team chooses who gets a free
    place for this session (Event.waitlist_mode = manual): the same tests as above, plus what
    changes."""

    def setUp(self):
        super().setUp()
        Event.objects.filter(pk=self.event.pk).update(waitlist_mode=Event.MANUAL)
        self.event.refresh_from_db()
        kwargs = {"dojo_id": self.dojo.id, "event_id": self.event.id, "registration_id": self.waiting.id}
        self.give_url = reverse("dojo_event_give_place", kwargs=kwargs)

    def test_removing_a_place_moves_the_waiting_list_up_and_mails_both_families(self):
        """Overridden: nobody moves up; the other managers are told, not the
        one who removed it."""
        from mailing.models import EmailMessage
        from notifications.models import Notification

        mentor = make_mentor(username="mentor1")
        add_member(self.dojo, mentor)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(self.remove_url), "The place stays free")
        self.assertNotContains(self.client.get(self.url), "Give a place")  # no place free yet
        response = self.client.post(self.remove_url, {"tell_family": "on"}, follow=True)
        self.assertContains(response, "The place is free: give it to a child on the waiting list.")
        self.waiting.refresh_from_db()
        self.assertTrue(self.waiting.waiting_list)
        self.assertTrue(EmailMessage.objects.filter(template_key="place_removed", recipient="p@example.com").exists())
        self.assertFalse(EmailMessage.objects.filter(template_key="waitlist_promoted").exists())
        self.assertFalse(Notification.objects.filter(recipient=self.owner).exists())
        notice = Notification.objects.get(recipient=mentor)
        self.assertEqual(notice.url, self.url)

    def test_a_mentor_gives_the_free_place(self):
        from mailing.models import EmailMessage

        mentor = make_mentor(username="mentor1")
        add_member(self.dojo, mentor)
        self.client.force_login(mentor)
        self.client.post(self.remove_url, {})
        self.assertContains(self.client.get(self.url), self.give_url)
        self.assertRedirects(self.client.post(self.give_url), self.url)
        self.waiting.refresh_from_db()
        self.assertFalse(self.waiting.waiting_list)
        self.assertTrue(
            EmailMessage.objects.filter(template_key="waitlist_promoted", recipient="w@example.com").exists()
        )

    def test_no_place_is_given_after_the_session_ended(self):
        self.client.force_login(self.owner)
        self.client.post(self.remove_url, {})
        self.event.start_time = timezone.now() - timedelta(days=1, hours=2)
        self.event.end_time = timezone.now() - timedelta(days=1)
        self.event.save()
        self.assertNotContains(self.client.get(self.url), self.give_url)
        self.client.post(self.give_url)
        self.waiting.refresh_from_db()
        self.assertTrue(self.waiting.waiting_list)


class SessionNoticeOrganisationTests(TestCase):
    """The organisation mails only for its own sessions (DATA_MODEL_NOTICES.md,
    open point 3): its role opens no dojo's session, only a membership of the
    session's dojo does, which for the organisation is its organisation dojo."""

    def setUp(self):
        from io import StringIO

        from django.core.management import call_command

        from accounts.models import Guardianship, OrganisationRole

        call_command("load_mail_templates", stdout=StringIO())
        self.admin = make_champion(username="orgadmin")
        OrganisationRole.objects.create(account=self.admin, role=OrganisationRole.ADMIN)
        self.org_dojo = make_dojo("CoderDojo Girlz", champion=self.admin, kind=Dojo.ORGANISATION)
        self.dojo = make_dojo("Ghent", champion=make_champion(username="ghent"))
        start = timezone.now() + timedelta(days=7)
        parent = User.objects.create(username="parent", email="p@example.com")
        child = Ninja.objects.create(name="Emma")
        Guardianship.objects.create(guardian=parent, ninja=child)
        self.events = {}
        for dojo in (self.org_dojo, self.dojo):
            event = Event.objects.create(
                name="Session",
                dojo=dojo,
                status=Event.OPEN,
                start_time=start,
                end_time=start + timedelta(hours=2),
                places=10,
            )
            Registration.objects.create(event=event, ninja=child, waiting_list=False, position=1)
            self.events[dojo] = event

    def _urls(self, dojo):
        kwargs = {"dojo_id": dojo.id, "event_id": self.events[dojo].id}
        return [reverse(name, kwargs=kwargs) for name in ("dojo_event_notify", "dojo_event_cancel")]

    def test_an_organisation_admin_cannot_mail_or_cancel_a_dojos_session(self):
        self.client.force_login(self.admin)
        for url in self._urls(self.dojo):
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(
                self.client.post(url, {"kind": "message", "subject": "x", "message": "x"}).status_code, 404
            )
        self.assertEqual(self.events[self.dojo].notices.count(), 0)

    def test_it_mails_the_families_of_its_own_sessions(self):
        self.client.force_login(self.admin)
        for url in self._urls(self.org_dojo):
            self.assertEqual(self.client.get(url).status_code, 200)
        notify_url = self._urls(self.org_dojo)[0]
        self.client.post(
            notify_url, {"kind": "message", "audience": "both", "subject": "Hi", "message": "See you!", "send": "1"}
        )
        self.assertEqual(self.events[self.org_dojo].notices.count(), 1)


class DojoEventRegistrationsCsvTests(TestCase):
    def setUp(self):
        from accounts.models import Guardianship
        from events.models import EventQuestion, RegistrationAnswer

        self.owner = make_champion(username="csv-owner")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.event = Event.objects.create(
            dojo=self.dojo,
            name="Saturday",
            places=1,
            start_time=timezone.now() + timedelta(days=5),
            end_time=timezone.now() + timedelta(days=5, hours=2),
            status=Event.OPEN,
        )
        self.question = EventQuestion.objects.create(event=self.event, text="Laptop?", position=1)
        parent = User.objects.create_user(username="parent-csv", email="parent-csv@example.com", password="x")
        self.in_ninja = Ninja.objects.create(
            name="Ada",
            family_name="Lovelace",
            date_of_birth=date.today().replace(year=date.today().year - 10),
            allergies_notes="peanuts",
        )
        self.formula_ninja = Ninja.objects.create(name="=SUM(A1)", family_name="Evil")
        for ninja in (self.in_ninja, self.formula_ninja):
            Guardianship.objects.create(guardian=parent, ninja=ninja, relation=Guardianship.PARENT)
        self.confirmed = Registration.objects.create(
            event=self.event, ninja=self.in_ninja, waiting_list=False, position=1
        )
        self.waiting = Registration.objects.create(
            event=self.event, ninja=self.formula_ninja, waiting_list=True, position=1
        )
        RegistrationAnswer.objects.create(registration=self.confirmed, question=self.question, answer=True)
        self.url = reverse("dojo_event_registrations_csv", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def test_anonymous_is_sent_to_login(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_someone_outside_the_team_gets_404(self):
        self.client.force_login(make_champion(username="csv-other"))
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_download_lists_children_answers_and_waiting_list(self):
        import csv as csvmodule
        import io

        self.client.force_login(self.owner)
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/csv"))
        self.assertIn("attachment", response["Content-Disposition"])
        text = response.content.decode("utf-8-sig")
        rows = list(csvmodule.reader(io.StringIO(text)))
        self.assertEqual(rows[0][-1], "Laptop?")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][0], "Ada Lovelace")
        self.assertEqual(rows[1][1], "10")
        self.assertEqual(rows[1][-1], "Yes")
        # The waiting list comes after, with its position; the name can't run as a formula.
        self.assertEqual(rows[2][0], "'=SUM(A1) Evil")
        self.assertEqual(rows[2][4], "1")
        # Minimised: no health notes, no parent contact details.
        self.assertNotIn("peanuts", text)
        self.assertNotIn("parent-csv@example.com", text)

    def test_a_session_registering_elsewhere_has_no_list(self):
        organisation = make_dojo("Org", champion=self.owner, kind=Dojo.ORGANISATION)
        external = Event.objects.create(
            dojo=organisation,
            name="CP",
            places=0,
            start_time=timezone.now(),
            end_time=timezone.now() + timedelta(hours=1),
            external_registration_url="https://example.com",
        )
        self.client.force_login(self.owner)
        url = reverse("dojo_event_registrations_csv", kwargs={"dojo_id": organisation.id, "event_id": external.id})
        self.assertEqual(self.client.get(url).status_code, 404)


class AddChildToAttendanceTests(TestCase):
    """The team adds a child of its own dojo to a session's list
    (dojo_event_attendance_add, events.registrations.add_by_team)."""

    def setUp(self):
        from accounts.models import Guardianship

        self.owner = make_champion(username="add-owner")
        self.dojo = make_dojo("Ghent", champion=self.owner)
        self.other = make_dojo("Antwerp")
        now = timezone.now()
        self.event = Event.objects.create(
            name="Session",
            dojo=self.dojo,
            status=Event.OPEN,
            start_time=now + timedelta(days=3),
            end_time=now + timedelta(days=3, hours=2),
            places=1,
        )
        self.parent = User.objects.create(username="add-parent", email="add@example.com")
        self.full = Ninja.objects.create(name="Booked", home_dojo=self.dojo)
        self.walk_in = Ninja.objects.create(name="Walkin", home_dojo=self.dojo)
        self.waiting = Ninja.objects.create(name="Waiting", home_dojo=self.dojo)
        self.visitor = Ninja.objects.create(name="Visitor", home_dojo=self.other)
        for kid in (self.full, self.walk_in, self.waiting, self.visitor):
            Guardianship.objects.create(guardian=self.parent, ninja=kid)
        Registration.objects.create(event=self.event, ninja=self.full, waiting_list=False, position=1)
        self.waiting_row = Registration.objects.create(
            event=self.event, ninja=self.waiting, waiting_list=True, position=2
        )

    def _url(self):
        return reverse("dojo_event_attendance_add", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def _page(self):
        return reverse("dojo_event_attendance", kwargs={"dojo_id": self.dojo.id, "event_id": self.event.id})

    def test_the_list_offers_the_dojos_children_without_a_place(self):
        self.client.force_login(self.owner)
        response = self.client.get(self._page())
        form = response.context["add_child_form"]
        self.assertEqual(set(form.fields["ninja"].queryset), {self.walk_in, self.waiting})
        self.assertContains(response, "Add a child from your dojo")
        self.assertContains(response, "Waiting (on the waiting list)")

    def test_adding_a_child_gives_a_place_even_when_full(self):
        self.client.force_login(self.owner)
        response = self.client.post(self._url(), {"ninja": self.walk_in.pk})
        self.assertRedirects(response, self._page())
        registration = Registration.objects.get(event=self.event, ninja=self.walk_in)
        self.assertFalse(registration.waiting_list)
        self.assertIsNone(registration.attended)  # the session hasn't started

    def test_a_child_on_the_waiting_list_moves_off_it(self):
        self.client.force_login(self.owner)
        self.client.post(self._url(), {"ninja": self.waiting.pk}, HTTP_HX_REQUEST="true")
        self.waiting_row.refresh_from_db()
        self.assertFalse(self.waiting_row.waiting_list)
        self.assertEqual(Registration.objects.filter(event=self.event, ninja=self.waiting).count(), 1)

    def test_once_started_the_child_is_marked_present(self):
        Event.objects.filter(pk=self.event.pk).update(
            start_time=timezone.now() - timedelta(minutes=30), end_time=timezone.now() + timedelta(hours=1)
        )
        self.client.force_login(self.owner)
        response = self.client.post(self._url(), {"ninja": self.walk_in.pk}, HTTP_HX_REQUEST="true")
        self.assertTemplateUsed(response, "dojos/partials/_attendance.html")
        self.assertContains(response, "Walkin")
        self.assertTrue(Registration.objects.get(event=self.event, ninja=self.walk_in).attended)

    def test_a_child_of_another_dojo_is_refused(self):
        self.client.force_login(self.owner)
        response = self.client.post(self._url(), {"ninja": self.visitor.pk}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Pick a child to add.")
        self.assertFalse(Registration.objects.filter(event=self.event, ninja=self.visitor).exists())

    def test_the_service_refuses_a_child_with_a_place(self):
        from events import registrations

        with self.assertRaisesMessage(registrations.RegistrationError, "already has a place"):
            registrations.add_by_team(self.event, self.full)
        with self.assertRaisesMessage(registrations.RegistrationError, "home dojo"):
            registrations.add_by_team(self.event, self.visitor)

    def test_not_on_a_cancelled_session(self):
        from events import registrations

        Event.objects.filter(pk=self.event.pk).update(status=Event.CANCELLED)
        with self.assertRaises(registrations.RegistrationError):
            registrations.add_by_team(Event.objects.get(pk=self.event.pk), self.walk_in)
        self.client.force_login(self.owner)
        self.assertIsNone(self.client.get(self._page()).context["add_child_form"])

    def test_get_does_nothing(self):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self._url()).status_code, 302)
        self.assertFalse(Registration.objects.filter(event=self.event, ninja=self.walk_in).exists())

    def test_someone_off_the_team_gets_404(self):
        self.client.force_login(make_champion(username="add-outsider"))
        self.assertEqual(self.client.post(self._url(), {"ninja": self.walk_in.pk}).status_code, 404)
        self.assertFalse(Registration.objects.filter(event=self.event, ninja=self.walk_in).exists())


class OrganisationDojoPagesTests(TestCase):
    """The organisation dashboard's Dojos pages and temporary access to a
    dojo's admin area (dojos.manage, dojos.temporary_access, DATA_MODEL.md
    §34): the Dojos area (the admin role) sees every dojo and its team; with
    a valid background check it opens a dojo's admin area for 12 hours with
    the champion's capabilities minus the team-only ones; the champion and
    the other admins are told."""

    PASSWORD = "correct-horse-battery-staple"

    def setUp(self):
        from accounts.models import OrganisationRole

        self.admin = make_mentor(username="org-admin", email="org-admin@example.com", first_name="Ann")
        self.admin.set_password(self.PASSWORD)
        self.admin.save()
        OrganisationRole.objects.create(account=self.admin, role=OrganisationRole.ADMIN)
        self.other_admin = User.objects.create(username="org-admin2", email="org-admin2@example.com")
        OrganisationRole.objects.create(account=self.other_admin, role=OrganisationRole.ADMIN)
        self.champion = make_champion(username="ghent-champ", email="champ@example.com", first_name="Chris")
        self.dojo = make_dojo("Ghent", champion=self.champion)
        self.mentor = make_mentor(username="ghent-mentor", email="mentor@example.com", first_name="Mo")
        add_member(self.dojo, self.mentor)
        self.draft = make_dojo("Draft dojo", status=Dojo.DRAFT)

    def _ask(self, reason="Help the champion", password=None, user=None):
        self.client.force_login(user or self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                reverse("manage_dojo_detail", args=[self.dojo.pk]),
                {"reason": reason, "password": password or self.PASSWORD},
            )

    def _grant(self, user=None, **fields):
        from .models import DojoAccessGrant

        now = timezone.now()
        values = {"started_at": now, "expires_at": now + timedelta(hours=12), "reason": "Help"} | fields
        return DojoAccessGrant.objects.create(account=user or self.admin, dojo=self.dojo, **values)

    # --- the overview ---------------------------------------------------------------

    def test_the_list_filters_on_what_needs_attention(self):
        lonely = make_dojo("Lonely")  # active, no champion
        start = timezone.now() + timedelta(days=5)
        Event.objects.create(
            name="Next",
            dojo=lonely,
            status=Event.OPEN,
            places=5,
            start_time=start,
            end_time=start + timedelta(hours=2),
        )
        self.client.force_login(self.admin)
        url = reverse("manage_dojo_list")
        response = self.client.get(url, {"attention": "no_champion"})
        self.assertEqual([d.name for d in response.context["page"]], ["Lonely"])
        response = self.client.get(url, {"attention": "nothing_planned"})
        self.assertEqual([d.name for d in response.context["page"]], ["Ghent"])
        self._grant(user=self.other_admin)
        response = self.client.get(url, {"attention": "temporary_access"})
        self.assertEqual([d.name for d in response.context["page"]], ["Ghent"])
        response = self.client.get(url, {"attention": "bogus"})
        self.assertEqual(response.context["attention"], "")

    def test_the_list_shows_every_dojo_with_its_champion(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_dojo_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ghent")
        self.assertContains(response, "Draft dojo")
        self.assertContains(response, self.champion.team_name)
        self.assertContains(response, "No champion")

    def test_the_list_searches_team_members_and_filters_by_status(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_dojo_list"), {"q": "mentor@example.com"})
        self.assertEqual([d.name for d in response.context["page"].object_list], ["Ghent"])
        response = self.client.get(reverse("manage_dojo_list"), {"status": Dojo.DRAFT})
        self.assertEqual([d.name for d in response.context["page"].object_list], ["Draft dojo"])

    def test_the_dojo_page_shows_the_team_with_contact_details(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_dojo_detail", args=[self.dojo.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "champ@example.com")
        self.assertContains(response, "mentor@example.com")
        self.assertContains(response, "Ask for access")

    def test_only_the_dojos_area_opens_the_pages(self):
        from accounts.models import OrganisationRole

        reviewer = User.objects.create(username="org-rev")
        OrganisationRole.objects.create(account=reviewer, role=OrganisationRole.REVIEWER)
        for user in (reviewer, self.champion, self.mentor):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("manage_dojo_list")).status_code, 404)
            self.assertEqual(self.client.get(reverse("manage_dojo_detail", args=[self.dojo.pk])).status_code, 404)

    def test_the_overview_links_to_the_dojos(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("manage_home")), f'href="{reverse("manage_dojo_list")}"')

    # --- asking for access ----------------------------------------------------------

    def test_asking_opens_the_admin_area_for_twelve_hours_and_tells_people(self):
        from notifications.models import Notification

        from .models import DojoAccessGrant

        response = self._ask()
        self.assertRedirects(response, reverse("dojo_dashboard", args=[self.dojo.pk]))
        grant = DojoAccessGrant.objects.get()
        self.assertEqual((grant.account, grant.dojo, grant.reason), (self.admin, self.dojo, "Help the champion"))
        self.assertEqual(grant.expires_at - grant.started_at, timedelta(hours=12))
        told = Notification.objects.get(recipient=self.champion)
        self.assertEqual(told.dojo, self.dojo)
        self.assertIn("Help the champion", told.text)
        self.assertLessEqual(len(told.text), 300)
        self.assertTrue(Notification.objects.get(recipient=self.other_admin).organisation)
        self.assertFalse(Notification.objects.filter(recipient=self.admin).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.mentor).exists())

    def test_a_wrong_password_or_no_reason_opens_nothing(self):
        from .models import DojoAccessGrant

        self.assertEqual(self._ask(password="wrong").status_code, 200)
        self.assertEqual(self._ask(reason="").status_code, 200)
        self.assertFalse(DojoAccessGrant.objects.exists())

    def test_without_a_valid_background_check_there_is_no_access(self):
        from .models import DojoAccessGrant

        self.admin.background_check_expires_at = timezone.now() - timedelta(days=1)
        self.admin.save()
        response = self._ask()
        self.assertNotContains(response, "Ask for access")
        self.assertFalse(DojoAccessGrant.objects.exists())
        # A grant made some other way doesn't let the account in either.
        self._grant()
        self.assertEqual(self.client.get(reverse("dojo_dashboard", args=[self.dojo.pk])).status_code, 404)

    # --- using it -------------------------------------------------------------------

    def test_without_a_grant_the_admin_area_is_a_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("dojo_dashboard", args=[self.dojo.pk])).status_code, 404)

    def test_a_grant_opens_the_champions_pages_with_a_note(self):
        self._grant()
        self.client.force_login(self.admin)
        for name in ("dojo_dashboard", "dojo_manage", "dojo_team_manage", "dojo_event_list", "dojo_members"):
            response = self.client.get(reverse(name, args=[self.dojo.pk]))
            self.assertEqual(response.status_code, 200, name)
            self.assertContains(response, "temporary organisation access")
        response = self.client.get(reverse("dojo_team_manage", args=[self.dojo.pk]))
        self.assertNotContains(response, "Leave team")
        self.assertNotContains(response, "Promote a youth mentor")
        self.assertNotContains(response, "Hand over the champion role")

    def test_a_grant_never_opens_another_dojo(self):
        other = make_dojo("Antwerp", champion=make_champion(username="antwerp-champ"))
        self._grant()
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("dojo_dashboard", args=[other.pk])).status_code, 404)

    def test_the_capabilities_are_the_champions_minus_the_team_only_ones(self):
        grant = self._grant()
        self.client.force_login(self.admin)
        request = self.client.get(reverse("dojo_dashboard", args=[self.dojo.pk])).wsgi_request
        dojo_access = access.require_dojo_access(request, self.dojo.pk)
        self.assertEqual((dojo_access.role, dojo_access.grant), (access.ORGANISATION, grant))
        self.assertIsNone(dojo_access.membership)
        self.assertTrue(dojo_access.can_view_health_notes)
        self.assertTrue(dojo_access.can_manage_lifecycle)
        self.assertFalse(dojo_access.can_award_belts)
        self.assertFalse(dojo_access.can_award_badges)
        self.assertFalse(dojo_access.can_message_families)
        self.assertFalse(dojo_access.is_champion)

    def test_leaving_the_team_needs_a_place_on_it(self):
        self._grant()
        self.client.force_login(self.admin)
        response = self.client.post(reverse("dojo_team_action", args=[self.dojo.pk]), {"action": "leave"})
        self.assertEqual(response.status_code, 403)

    def test_a_sessions_page_opens_without_your_part(self):
        event = Event.objects.create(
            dojo=self.dojo,
            name="Saturday session",
            start_time=timezone.now() + timedelta(days=3),
            end_time=timezone.now() + timedelta(days=3, hours=2),
            places=10,
        )
        self._grant()
        self.client.force_login(self.admin)
        response = self.client.get(reverse("dojo_event_detail", args=[self.dojo.pk, event.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="my-part"')
        url = reverse("dojo_event_team_self", args=[self.dojo.pk, event.pk, "join"])
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_the_switcher_lists_the_dojo_under_temporary_access(self):
        cache.clear()
        self._grant()
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_dojo_list"))
        self.assertContains(response, "Temporary access")

    # --- ending it ------------------------------------------------------------------

    def test_an_expired_grant_stops_at_once_and_the_job_records_it(self):
        from . import temporary_access
        from .models import DojoAccessGrant

        grant = self._grant(
            started_at=timezone.now() - timedelta(hours=13), expires_at=timezone.now() - timedelta(hours=1)
        )
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("dojo_dashboard", args=[self.dojo.pk])).status_code, 404)
        self.assertEqual(temporary_access.close_expired(), 1)
        grant.refresh_from_db()
        self.assertEqual(grant.end_reason, DojoAccessGrant.EXPIRED)

    def test_losing_the_role_ends_it(self):
        from .models import DojoAccessGrant

        grant = self._grant()
        self.admin.organisation_roles.all().delete()
        self.client.force_login(User.objects.get(pk=self.admin.pk))
        self.assertEqual(self.client.get(reverse("dojo_dashboard", args=[self.dojo.pk])).status_code, 404)
        grant.refresh_from_db()
        self.assertEqual(grant.end_reason, DojoAccessGrant.ACCESS_LOST)

    def test_ending_your_own_access(self):
        from .models import DojoAccessGrant

        grant = self._grant()
        self.client.force_login(self.admin)
        response = self.client.post(reverse("manage_dojo_access_end", args=[self.dojo.pk, grant.pk]))
        self.assertRedirects(response, reverse("manage_dojo_detail", args=[self.dojo.pk]))
        grant.refresh_from_db()
        self.assertEqual((grant.end_reason, grant.ended_by), (DojoAccessGrant.ENDED, self.admin))
        self.assertEqual(self.client.get(reverse("dojo_dashboard", args=[self.dojo.pk])).status_code, 404)

    def test_another_admin_can_end_it_and_nobody_else(self):
        from .models import DojoAccessGrant

        grant = self._grant()
        url = reverse("manage_dojo_access_end", args=[self.dojo.pk, grant.pk])
        self.client.force_login(self.champion)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.other_admin)
        self.client.post(url)
        grant.refresh_from_db()
        self.assertEqual((grant.end_reason, grant.ended_by), (DojoAccessGrant.REVOKED, self.other_admin))

    def test_the_grant_is_in_the_audit_log(self):
        from auditlog.models import LogEntry

        grant = self._grant()
        self.assertTrue(LogEntry.objects.get_for_object(grant).exists())
