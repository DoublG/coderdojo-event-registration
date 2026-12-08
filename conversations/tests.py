import json
from datetime import timedelta
from io import BytesIO, StringIO
from unittest import mock
from unittest.mock import patch

from asgiref.sync import sync_to_async
from auditlog.models import LogEntry
from channels.testing import WebsocketCommunicator
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Guardianship, Ninja, OrganisationRole, User
from dojos.models import Dojo
from dojos.testing import add_member, make_champion, make_dojo, make_mentor
from events.models import Event, Registration, RegistrationCancellation
from mailing.categories import MailCategory
from mailing.models import EmailMessage
from mailing.preferences import set_preference
from notifications.models import Notification

from . import announce, services
from .models import (
    Attachment,
    ChatSettings,
    Conversation,
    Delivery,
    Message,
    Participant,
    Poll,
    PollOption,
    PollVote,
    Reaction,
    SavedMessage,
    Side,
    VisitorRequest,
)
from .services import ConversationError

IN_MEMORY_CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}


def make_family(username="parent", dojo=None, child="Emma"):
    parent = User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pw",
        first_name=username.title(),
        last_name="Peeters",
    )
    ninja = Ninja.objects.create(name=child, family_name="Peeters", home_dojo=dojo)
    Guardianship.objects.create(guardian=parent, ninja=ninja)
    return parent, ninja


class ChatTestMixin:
    def setUp(self):
        super().setUp()
        cache.clear()
        self.champion = make_champion(username="champ", first_name="Anna", email="anna@example.com")
        self.dojo = make_dojo("Ghent", champion=self.champion)
        self.mentor = make_mentor(username="mentor", first_name="Bram", email="bram@example.com")
        add_member(self.dojo, self.mentor)
        self.parent, self.ninja = make_family(dojo=self.dojo)

    def family_chat(self):
        return services.open_as_family(self.parent, self.dojo)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class ChatAccessTests(ChatTestMixin, TestCase):
    def test_message_this_dojo_opens_the_familys_chat(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("chat_with_dojo", args=[self.dojo.pk]) + f"?ninja={self.ninja.pk}")
        chat = Conversation.objects.get(dojo=self.dojo, family=self.parent)
        self.assertRedirects(response, reverse("chat_conversation", args=[chat.pk]) + f"?ninja={self.ninja.pk}")
        self.assertTrue(Participant.objects.filter(conversation=chat, user=self.parent, side=Side.FAMILY).exists())

    def test_logged_out_goes_to_the_login(self):
        response = self.client.get(reverse("chat_with_dojo", args=[self.dojo.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_a_dojo_that_isnt_public_gives_404(self):
        draft = make_dojo("Draft", status="draft")
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(reverse("chat_with_dojo", args=[draft.pk])).status_code, 404)

    def test_a_childs_own_login_has_no_chat(self):
        kid = User.objects.create_user(username="kid", password="pw", account_type=User.NINJA)
        self.client.force_login(kid)
        self.assertEqual(self.client.get(reverse("chat_home")).status_code, 404)
        self.assertEqual(self.client.get(reverse("chat_with_dojo", args=[self.dojo.pk])).status_code, 404)

    def test_the_family_and_the_whole_team_read_it_nobody_else(self):
        chat = self.family_chat()
        url = reverse("chat_conversation", args=[chat.pk])
        for user in (self.parent, self.champion, self.mentor):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 200, user)
        other_parent, _ninja = make_family("other")
        other_champion = make_champion(username="other_champ")
        make_dojo("Antwerp", champion=other_champion)
        for user in (other_parent, other_champion):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 404, user)

    def test_a_mentor_whose_check_lapsed_gets_404(self):
        chat = self.family_chat()
        self.mentor.background_check_expires_at = timezone.now() - timedelta(days=1)
        self.mentor.save()
        self.client.force_login(self.mentor)
        self.assertEqual(self.client.get(reverse("chat_conversation", args=[chat.pk])).status_code, 404)

    def test_a_mentor_who_is_the_family_is_the_family_there(self):
        _parent_ninja = Ninja.objects.create(name="Lou", home_dojo=self.dojo)
        Guardianship.objects.create(guardian=self.mentor, ninja=_parent_ninja)
        chat = services.open_as_family(self.mentor, self.dojo)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[chat.pk]))
        self.assertEqual(response.context["side"], Side.FAMILY)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class WritingTests(ChatTestMixin, TestCase):
    def test_a_family_writes_and_the_team_is_told(self):
        chat = self.family_chat()
        self.client.force_login(self.parent)
        response = self.client.post(reverse("chat_send", args=[chat.pk]), {"body": "Can Emma come without a laptop?"})
        self.assertRedirects(
            response, reverse("chat_conversation", args=[chat.pk]) + "#latest", fetch_redirect_response=False
        )
        message = Message.objects.get()
        self.assertEqual(
            (message.side, message.author, message.author_name), (Side.FAMILY, self.parent, "Parent Peeters")
        )
        chat.refresh_from_db()
        self.assertTrue(chat.needs_answer)
        self.assertEqual(set(Delivery.objects.values_list("user", flat=True)), {self.champion.pk, self.mentor.pk})
        self.assertEqual(Notification.objects.filter(dojo=self.dojo).count(), 2)

    def test_htmx_send_returns_the_bubble_and_an_empty_box(self):
        chat = self.family_chat()
        self.client.force_login(self.parent)
        response = self.client.post(
            reverse("chat_send", args=[chat.pk]), {"body": "Hello"}, headers={"HX-Request": "true"}
        )
        self.assertContains(response, "Hello")
        self.assertContains(response, 'id="chat-compose"')
        self.assertContains(response, 'hx-swap-oob="true"')

    def test_an_empty_message_is_refused(self):
        chat = self.family_chat()
        self.client.force_login(self.parent)
        response = self.client.post(reverse("chat_send", args=[chat.pk]), {"body": "   "})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Message.objects.exists())

    def test_the_team_answers_and_the_family_is_told(self):
        chat = self.family_chat()
        services.write(chat, self.parent, "Question", side=Side.FAMILY)
        self.client.force_login(self.mentor)
        self.client.post(reverse("chat_send", args=[chat.pk]), {"body": "Yes, we have spares."})
        answer = Message.objects.get(side=Side.TEAM)
        self.assertEqual(answer.author_name, self.mentor.team_name)
        chat.refresh_from_db()
        self.assertFalse(chat.needs_answer)
        self.assertEqual(
            list(Delivery.objects.filter(message=answer).values_list("user", flat=True)), [self.parent.pk]
        )

    def test_about_a_child_and_a_session(self):
        chat = self.family_chat()
        event = Event.objects.create(
            name="Saturday",
            dojo=self.dojo,
            status=Event.OPEN,
            places=10,
            start_time=timezone.now() + timedelta(days=3),
            end_time=timezone.now() + timedelta(days=3, hours=2),
        )
        message = services.write(
            chat, self.parent, "About this", side=Side.FAMILY, about_ninja=self.ninja, about_event=event
        )
        self.assertEqual((message.about_ninja, message.about_event), (self.ninja, event))
        stranger = Ninja.objects.create(name="Not ours")
        with self.assertRaises(ConversationError):
            services.write(chat, self.parent, "x", side=Side.FAMILY, about_ninja=stranger)

    def test_message_the_family_from_a_child(self):
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_with_child", args=[self.dojo.pk, self.ninja.pk]))
        self.assertRedirects(
            response,
            reverse("chat_with_family", args=[self.dojo.pk, self.parent.pk]) + f"?ninja={self.ninja.pk}",
            fetch_redirect_response=False,
        )
        response = self.client.get(response.url)
        chat = Conversation.objects.get(dojo=self.dojo, family=self.parent)
        self.assertRedirects(response, reverse("chat_conversation", args=[chat.pk]) + f"?ninja={self.ninja.pk}")

    def test_a_child_with_two_parents_offers_a_choice(self):
        second = User.objects.create_user(username="second", password="pw", first_name="Sam")
        Guardianship.objects.create(guardian=second, ninja=self.ninja)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_with_child", args=[self.dojo.pk, self.ninja.pk]))
        self.assertTemplateUsed(response, "conversations/pick_family.html")
        self.assertEqual(set(response.context["families"]), {self.parent, second})

    def test_the_team_cant_reach_a_family_that_isnt_its_own(self):
        stranger, stranger_child = make_family("stranger")
        self.client.force_login(self.mentor)
        self.assertEqual(
            self.client.get(reverse("chat_with_child", args=[self.dojo.pk, stranger_child.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.get(reverse("chat_with_family", args=[self.dojo.pk, stranger.pk])).status_code, 404
        )

    def test_a_family_booked_at_a_session_is_reachable(self):
        visitor, visiting_child = make_family("visitor")
        event = Event.objects.create(
            name="Saturday",
            dojo=self.dojo,
            status=Event.OPEN,
            places=10,
            start_time=timezone.now() + timedelta(days=3),
            end_time=timezone.now() + timedelta(days=3, hours=2),
        )
        Registration.objects.create(event=event, ninja=visiting_child, waiting_list=False, position=1)
        self.assertEqual(services.open_as_team(self.mentor, self.dojo, visitor).family, visitor)

    @override_settings(MESSAGES_TEAM_FIRST_PER_DAY=1)
    def test_writing_first_is_limited_per_day_answering_never(self):
        second, _child = make_family("second", dojo=self.dojo, child="Lou")
        first_chat = services.open_as_team(self.mentor, self.dojo, self.parent)
        services.write(first_chat, self.mentor, "Hi!", side=Side.TEAM)
        second_chat = services.open_as_team(self.mentor, self.dojo, second)
        with self.assertRaises(ConversationError):
            services.write(second_chat, self.mentor, "Hi!", side=Side.TEAM)
        # An answer to a family that wrote isn't a first contact.
        services.write(second_chat, second, "Question", side=Side.FAMILY)
        services.write(second_chat, self.mentor, "Answer", side=Side.TEAM)
        services.write(first_chat, self.mentor, "And another thing", side=Side.TEAM)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class MessageActionTests(ChatTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.chat = self.family_chat()
        self.message = services.write(self.chat, self.parent, "Typo here", side=Side.FAMILY)

    def test_edit_within_fifteen_minutes(self):
        self.client.force_login(self.parent)
        self.client.post(reverse("chat_message_edit", args=[self.message.pk]), {"body": "No typo"})
        self.message.refresh_from_db()
        self.assertEqual(self.message.body, "No typo")
        self.assertIsNotNone(self.message.edited_at)
        with self.assertRaises(ConversationError):
            services.edit(self.message, self.parent, "Late", now=timezone.now() + timedelta(minutes=16))

    def test_only_the_author_edits(self):
        self.client.force_login(self.mentor)
        self.assertEqual(self.client.get(reverse("chat_message_edit", args=[self.message.pk])).status_code, 404)
        with self.assertRaises(ConversationError):
            services.edit(self.message, self.mentor, "Mine now")

    def test_delete_for_everyone_empties_the_text(self):
        services.react(self.message, self.mentor, "👍")
        self.client.force_login(self.parent)
        self.client.post(reverse("chat_message_delete", args=[self.message.pk]))
        self.message.refresh_from_db()
        self.assertEqual((self.message.body, self.message.deleted_by), ("", Message.AUTHOR))
        self.assertFalse(Reaction.objects.exists())

    def test_the_family_cant_delete_after_a_day_the_team_removes_any_time(self):
        with self.assertRaises(ConversationError):
            services.delete(self.message, self.parent, Side.FAMILY, now=timezone.now() + timedelta(hours=25))
        services.delete(self.message, self.mentor, Side.TEAM, now=timezone.now() + timedelta(days=10))
        self.message.refresh_from_db()
        self.assertEqual(self.message.deleted_by, Message.DOJO)

    def test_react_sets_changes_and_takes_back(self):
        self.client.force_login(self.mentor)
        url = reverse("chat_message_react", args=[self.message.pk])
        self.client.post(url, {"emoji": "👍"})
        self.assertEqual(Reaction.objects.get().emoji, "👍")
        self.client.post(url, {"emoji": "❤️"})
        self.assertEqual(Reaction.objects.get().emoji, "❤️")
        self.client.post(url, {"emoji": "❤️"})
        self.assertFalse(Reaction.objects.exists())
        with self.assertRaises(ConversationError):
            services.react(self.message, self.mentor, "🤖")

    def test_the_team_marks_done_and_mutes(self):
        self.client.force_login(self.mentor)
        self.client.post(reverse("chat_mark_done", args=[self.chat.pk]))
        self.chat.refresh_from_db()
        self.assertFalse(self.chat.needs_answer)
        self.client.post(reverse("chat_mute", args=[self.chat.pk]), {"until": "week"})
        self.assertTrue(Participant.objects.get(conversation=self.chat, user=self.mentor).is_muted())

    def test_the_family_cant_mark_done(self):
        self.client.force_login(self.parent)
        self.assertEqual(self.client.post(reverse("chat_mark_done", args=[self.chat.pk])).status_code, 404)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS, MESSAGES_MAIL_DELAY_MINUTES=10)
class AnnounceTests(ChatTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        call_command("load_mail_templates", stdout=StringIO())
        self.chat = self.family_chat()
        self.later = timezone.now() + timedelta(minutes=11)

    def answer(self, text="Yes, we have spares."):
        return services.write(self.chat, self.mentor, text, side=Side.TEAM)

    def test_waits_for_the_delay_then_mails_every_unread_message_once(self):
        self.answer("First")
        self.answer("Second")
        self.assertEqual(announce.announce_due(), 0)
        self.assertEqual(announce.announce_due(now=self.later), 1)
        mail = EmailMessage.objects.get(user=self.parent)
        self.assertEqual((mail.category, mail.template_key), (MailCategory.MESSAGES, "chat_messages"))
        self.assertIn("First", mail.body)
        self.assertIn("Second", mail.body)
        self.assertEqual(
            set(Delivery.objects.filter(user=self.parent).values_list("outcome", flat=True)), {Delivery.MAILED}
        )
        self.assertEqual(announce.announce_due(now=self.later), 0)

    def test_read_in_time_no_mail(self):
        self.answer()
        services.mark_read(self.chat, self.parent, Side.FAMILY)
        announce.announce_due(now=self.later)
        self.assertFalse(EmailMessage.objects.filter(user=self.parent).exists())
        self.assertEqual(Delivery.objects.get(user=self.parent).outcome, Delivery.READ)

    def test_a_muted_chat_isnt_mailed(self):
        services.mute(self.chat, self.parent, Side.FAMILY, "always")
        self.answer()
        announce.announce_due(now=self.later)
        self.assertFalse(EmailMessage.objects.filter(user=self.parent).exists())
        self.assertEqual(Delivery.objects.get(user=self.parent).outcome, Delivery.NOT_NOTIFIED)

    def test_once_a_day_goes_in_the_summary(self):
        ChatSettings.objects.create(user=self.parent, mail_frequency=ChatSettings.DAILY)
        self.answer()
        announce.announce_due(now=self.later)
        self.assertEqual(Delivery.objects.get(user=self.parent).outcome, Delivery.SUMMARY)
        self.assertEqual(announce.send_daily_summaries(now=self.later), 1)
        mail = EmailMessage.objects.get(user=self.parent)
        self.assertEqual(mail.template_key, "chat_summary")
        self.assertEqual(Delivery.objects.get(user=self.parent).outcome, Delivery.MAILED)

    def test_message_mail_switched_off_shows_not_notified_to_the_team(self):
        set_preference(self.parent, MailCategory.MESSAGES, False, source="preferences")
        message = self.answer()
        announce.announce_due(now=self.later)
        self.assertEqual(EmailMessage.objects.get(user=self.parent).status, EmailMessage.Status.SUPPRESSED)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[self.chat.pk]))
        bubble = next(b for b in response.context["bubbles"] if b.message.pk == message.pk)
        self.assertEqual(bubble.delivery, "not_notified")
        self.assertContains(response, "Not notified")

    def test_the_team_sees_mailed_at(self):
        message = self.answer()
        announce.announce_due(now=self.later)
        EmailMessage.objects.filter(user=self.parent).update(status=EmailMessage.Status.SENT, sent_at=self.later)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[self.chat.pk]))
        bubble = next(b for b in response.context["bubbles"] if b.message.pk == message.pk)
        self.assertEqual((bubble.delivery, bubble.tick), ("mailed", "delivered"))

    def test_the_team_is_mailed_about_a_familys_message(self):
        services.write(self.chat, self.parent, "Question", side=Side.FAMILY)
        self.assertEqual(announce.announce_due(now=self.later), 2)
        self.assertEqual(set(EmailMessage.objects.values_list("user", flat=True)), {self.champion.pk, self.mentor.pk})

    def test_read_ticks(self):
        message = self.answer()
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[self.chat.pk]))
        self.assertEqual(next(b for b in response.context["bubbles"] if b.message.pk == message.pk).tick, "sent")
        services.mark_read(self.chat, self.parent, Side.FAMILY)
        response = self.client.get(reverse("chat_conversation", args=[self.chat.pk]))
        self.assertEqual(next(b for b in response.context["bubbles"] if b.message.pk == message.pk).tick, "read")


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class ReportTests(ChatTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.chat = self.family_chat()
        services.write(self.chat, self.parent, "Something worrying", side=Side.FAMILY)
        self.admin = User.objects.create_user(username="orgadmin", password="pw")
        OrganisationRole.objects.create(account=self.admin, role=OrganisationRole.ADMIN)
        self.board = User.objects.create_user(username="board", password="pw")
        OrganisationRole.objects.create(account=self.board, role=OrganisationRole.BOARD)

    def test_reporting_tells_the_organisation(self):
        self.client.force_login(self.parent)
        response = self.client.post(reverse("chat_report", args=[self.chat.pk]), {"reason": "Rude answer"})
        self.assertRedirects(response, reverse("chat_conversation", args=[self.chat.pk]))
        self.chat.refresh_from_db()
        self.assertEqual((self.chat.report_reason, self.chat.reported_by), ("Rude answer", self.parent))
        self.assertTrue(Notification.objects.filter(recipient=self.admin, organisation=True).exists())

    def test_the_organisation_reads_only_reported_chats_and_it_is_recorded(self):
        self.client.force_login(self.admin)
        url = reverse("manage_reported_chat", args=[self.chat.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        services.report(self.chat, self.parent, "Rude answer")
        response = self.client.get(url)
        self.assertContains(response, "Something worrying")
        self.assertNotContains(response, "chat_message_react")
        self.assertTrue(LogEntry.objects.filter(action=LogEntry.Action.ACCESS, object_pk=str(self.chat.pk)).exists())
        self.assertContains(self.client.get(reverse("manage_reported_chats")), "Rude answer")

    def test_the_board_cant(self):
        services.report(self.chat, self.parent, "Rude answer")
        self.client.force_login(self.board)
        self.assertEqual(self.client.get(reverse("manage_reported_chats")).status_code, 404)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class ChatLogTests(ChatTestMixin, TestCase):
    """The organisation's chat log (conversations.manage.chat_log): every
    chat between a dojo and families or visitors, never a team chat,
    read-only, each opening recorded in the audit log."""

    def setUp(self):
        super().setUp()
        self.chat = self.family_chat()
        services.write(self.chat, self.parent, "When does it start?", side=Side.FAMILY)
        self.announcements = services.announcements(self.dojo)
        self.direct = services.start_direct(self.dojo, self.champion, [self.mentor])
        services.write(self.direct, self.champion, "Can you bring the laptops?", side=Side.TEAM)
        self.team = services.team_channel(self.dojo)
        self.admin = User.objects.create_user(username="orgadmin", password="pw")
        OrganisationRole.objects.create(account=self.admin, role=OrganisationRole.ADMIN)

    def test_the_log_lists_the_chats_with_families_never_the_teams_own(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_chat_log"))
        self.assertTemplateUsed(response, "conversations/manage/chat_log.html")
        self.assertEqual({c.pk for c in response.context["page"].object_list}, {self.chat.pk, self.announcements.pk})
        rows = {c.pk: c for c in response.context["page"].object_list}
        self.assertEqual(rows[self.chat.pk].log_title, self.parent.get_full_name() or self.parent.username)
        self.assertEqual(rows[self.chat.pk].message_count, 1)
        self.assertNotIn(Conversation.DIRECT, dict(response.context["kinds"]))
        self.assertNotIn(Conversation.TEAM_CHANNEL, dict(response.context["kinds"]))

    def test_the_log_filters_by_kind_and_name(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_chat_log"), {"kind": Conversation.DOJO_CHAT})
        self.assertEqual([c.pk for c in response.context["page"].object_list], [self.chat.pk])
        # A family's address finds its own chat and the Announcements it reads.
        response = self.client.get(reverse("manage_chat_log"), {"q": self.parent.email})
        self.assertEqual({c.pk for c in response.context["page"].object_list}, {self.chat.pk, self.announcements.pk})
        response = self.client.get(reverse("manage_chat_log"), {"q": "nobody@example.com"})
        self.assertEqual(response.context["page"].paginator.count, 0)
        # A team chat's kind isn't a filter: it shows the log as it is.
        for kind in (Conversation.DIRECT, "nonsense"):
            response = self.client.get(reverse("manage_chat_log"), {"kind": kind})
            self.assertEqual(response.context["kind"], "")
            self.assertEqual(response.context["page"].paginator.count, 2)

    def test_a_chats_page_shows_its_messages_read_only_and_is_recorded(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_chat_log_detail", args=[self.chat.pk]))
        self.assertContains(response, "When does it start?")
        self.assertNotContains(response, reverse("chat_send", args=[self.chat.pk]))
        self.assertNotContains(response, "chat_message_react")
        self.assertTrue(LogEntry.objects.filter(action=LogEntry.Action.ACCESS, object_pk=str(self.chat.pk)).exists())
        # Reading it changes nothing for the chat's own members.
        self.assertFalse(Participant.objects.filter(conversation=self.chat, user=self.admin).exists())

    def test_a_team_chat_is_never_opened_here(self):
        self.client.force_login(self.admin)
        for chat in (self.direct, self.team):
            self.assertEqual(self.client.get(reverse("manage_chat_log_detail", args=[chat.pk])).status_code, 404)
            self.assertFalse(LogEntry.objects.filter(action=LogEntry.Action.ACCESS, object_pk=str(chat.pk)).exists())

    def test_a_reported_team_chat_shows_files_by_name_only(self):
        message = services.write(self.direct, self.mentor, "The plan", side=Side.TEAM)
        # Only the row: the page never opens the file.
        Attachment.objects.create(
            message=message, file="chat/2026/12/plan.pdf", name="plan.pdf", size=8, content_type="application/pdf"
        )
        services.report(self.direct, self.mentor, "Not OK")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("manage_reported_chat", args=[self.direct.pk]))
        self.assertContains(response, "plan.pdf")
        self.assertNotContains(response, "/chat/file/")

    def test_only_the_communication_area_opens_it(self):
        board = User.objects.create_user(username="board", password="pw")
        OrganisationRole.objects.create(account=board, role=OrganisationRole.BOARD)
        for user in (board, self.champion, self.parent):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse("manage_chat_log")).status_code, 404)
            self.assertEqual(self.client.get(reverse("manage_chat_log_detail", args=[self.chat.pk])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("manage_chat_log")).status_code, 302)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class ChatPagesTests(ChatTestMixin, TestCase):
    def test_the_list_shows_both_sides(self):
        chat = self.family_chat()
        services.write(chat, self.parent, "Hello dojo", side=Side.FAMILY)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_home"))
        self.assertEqual([row.conversation for row in response.context["rows"]["team"]], [chat])
        self.assertContains(response, "Needs an answer")
        self.client.force_login(self.parent)
        response = self.client.get(reverse("chat_home"))
        self.assertEqual([row.title for row in response.context["rows"]["family"]], ["Ghent"])

    def test_opening_marks_it_read_and_clears_the_badge(self):
        chat = self.family_chat()
        services.write(chat, self.mentor, "Hi", side=Side.TEAM)
        self.assertEqual(services.unread_counts(self.parent)["family"], 1)
        self.client.force_login(self.parent)
        self.client.get(reverse("chat_conversation", args=[chat.pk]))
        self.assertEqual(services.unread_counts(self.parent)["family"], 0)

    def test_the_menu_and_the_account_page_link_to_chats(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("account_home"))
        self.assertContains(response, reverse("chat_home"))
        self.assertContains(response, reverse("chat_with_dojo", args=[self.dojo.pk]))

    def test_the_dojo_page_offers_message_this_dojo(self):
        self.client.force_login(self.parent)
        self.assertContains(
            self.client.get(reverse("dojo_detail", args=[self.dojo.pk])),
            reverse("chat_with_dojo", args=[self.dojo.pk]),
        )

    def test_the_dashboard_lists_families_waiting_two_days(self):
        chat = self.family_chat()
        services.write(chat, self.parent, "Hello?", side=Side.FAMILY, now=timezone.now() - timedelta(hours=49))
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.pk}))
        self.assertEqual(response.context["overview"].attention.unanswered_chats, 1)

    def test_earlier_messages_page_over_htmx(self):
        chat = self.family_chat()
        for number in range(55):
            services.write(chat, self.parent, f"Message {number}", side=Side.FAMILY)
        self.client.force_login(self.parent)
        response = self.client.get(reverse("chat_conversation", args=[chat.pk]))
        self.assertTrue(response.context["has_more"])
        oldest = response.context["oldest_id"]
        older = self.client.get(
            reverse("chat_conversation", args=[chat.pk]) + f"?before={oldest}", headers={"HX-Request": "true"}
        )
        self.assertContains(older, "Message 0")
        self.assertTemplateUsed(older, "conversations/partials/_older.html")

    def test_mail_settings(self):
        self.client.force_login(self.parent)
        self.client.post(reverse("chat_settings"), {"mail_frequency": ChatSettings.DAILY})
        self.assertEqual(services.mail_frequency(self.parent), ChatSettings.DAILY)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class PrivacyTests(ChatTestMixin, TestCase):
    def test_the_familys_export_holds_the_whole_chat(self):
        from privacy.export import export_person

        chat = self.family_chat()
        services.write(chat, self.parent, "Our question", side=Side.FAMILY)
        services.write(chat, self.mentor, "Our answer", side=Side.TEAM)
        exported = str(export_person(self.parent))
        self.assertIn("Our question", exported)
        self.assertIn("Our answer", exported)

    def test_erasing_the_family_empties_the_chat_and_retention_removes_it(self):
        from privacy.erasure import erase_person
        from privacy.retention import remove_old_messages

        chat = self.family_chat()
        services.write(chat, self.parent, "Our question", side=Side.FAMILY)
        services.write(chat, self.mentor, "Our answer", side=Side.TEAM)
        erase_person(self.parent)
        self.assertEqual(set(Message.objects.values_list("body", flat=True)), {""})
        chat.refresh_from_db()
        self.assertIsNone(chat.family)
        remove_old_messages()
        self.assertFalse(Conversation.objects.filter(pk=chat.pk).exists())

    @override_settings(MESSAGES_RETENTION_DAYS=365)
    def test_retention_deletes_old_messages_and_empty_chats(self):
        from privacy.retention import remove_old_messages

        chat = self.family_chat()
        services.write(chat, self.parent, "Old", side=Side.FAMILY, now=timezone.now() - timedelta(days=400))
        services.write(chat, self.parent, "New", side=Side.FAMILY)
        self.assertEqual(remove_old_messages(), 1)
        self.assertEqual(list(Message.objects.values_list("body", flat=True)), ["New"])
        Conversation.objects.filter(pk=chat.pk).update(created_at=timezone.now() - timedelta(days=400))
        Message.objects.all().delete()
        remove_old_messages()
        self.assertFalse(Conversation.objects.filter(pk=chat.pk).exists())


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS, MESSAGES_MAIL_DELAY_MINUTES=10)
class TeamChatTests(ChatTestMixin, TestCase):
    """Phase 2: the dojo's team space (DATA_MODEL_MESSAGES.md §32, decision
    20). Team chats are their joined members' only."""

    def setUp(self):
        super().setUp()
        self.third = make_mentor(username="third", first_name="Cas", email="cas@example.com")
        self.third_membership = add_member(self.dojo, self.third)

    def test_team_follows_the_whole_team(self):
        team = services.team_channel(self.dojo)
        self.assertEqual(set(services.members(team)), {self.champion, self.mentor, self.third})
        with self.captureOnCommitCallbacks(execute=True):
            self.third_membership.status = "dormant"
            self.third_membership.save()
        self.assertEqual(set(services.members(team)), {self.champion, self.mentor})
        self.client.force_login(self.third)
        self.assertEqual(self.client.get(reverse("chat_conversation", args=[team.pk])).status_code, 404)

    def test_a_youth_mentor_is_never_in_a_team_chat(self):
        kid = User.objects.create_user(username="youth", password="pw", account_type=User.NINJA)
        add_member(self.dojo, kid, role="youth_mentor")
        team = services.team_channel(self.dojo)
        self.assertNotIn(kid, services.members(team))
        with self.assertRaises(ConversationError):
            services.start_direct(self.dojo, self.mentor, [kid])

    def test_a_sessions_channel_follows_its_team(self):
        event = Event.objects.create(
            name="Saturday",
            dojo=self.dojo,
            status=Event.OPEN,
            places=10,
            start_time=timezone.now() + timedelta(days=3),
            end_time=timezone.now() + timedelta(days=3, hours=2),
        )
        event.team.add(self.dojo.memberships.get(user=self.mentor))
        channel = services.session_channel(event)
        self.assertEqual(set(services.members(channel)), {self.mentor})
        with self.captureOnCommitCallbacks(execute=True):
            event.team.add(self.third_membership)
        self.assertEqual(set(services.members(channel)), {self.mentor, self.third})
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_session_team", args=[self.dojo.pk, event.pk]))
        self.assertRedirects(response, reverse("chat_conversation", args=[channel.pk]))

    def test_a_closed_sessions_channel_is_read_only(self):
        event = Event.objects.create(
            name="Long ago",
            dojo=self.dojo,
            status=Event.CLOSED,
            places=10,
            start_time=timezone.now() - timedelta(days=40),
            end_time=timezone.now() - timedelta(days=40, hours=-2),
        )
        event.team.add(self.dojo.memberships.get(user=self.mentor))
        channel = services.session_channel(event)
        with self.assertRaises(ConversationError):
            services.write(channel, self.mentor, "Late", side=Side.TEAM)

    def test_a_direct_message_is_its_members_only_not_even_the_champions(self):
        direct = services.start_direct(self.dojo, self.mentor, [self.third])
        self.assertEqual(services.start_direct(self.dojo, self.third, [self.mentor]), direct)
        url = reverse("chat_conversation", args=[direct.pk])
        for user, status in ((self.mentor, 200), (self.third, 200), (self.champion, 404), (self.parent, 404)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, status, user)

    def test_a_family_is_never_in_a_team_chat(self):
        with self.assertRaises(ConversationError):
            services.start_direct(self.dojo, self.mentor, [self.parent])
        with self.assertRaises(ConversationError):
            services.create_channel(self.dojo, self.mentor, "crew", [self.parent])
        with self.assertRaises(ConversationError):
            services.start_direct(self.dojo, self.parent, [self.mentor])

    def test_a_direct_message_has_at_most_eight_people(self):
        others = [make_mentor(username=f"m{i}", email=f"m{i}@example.com") for i in range(8)]
        for other in others:
            add_member(self.dojo, other)
        with self.assertRaises(ConversationError):
            services.start_direct(self.dojo, self.mentor, others)

    def test_make_a_channel_and_manage_it(self):
        self.client.force_login(self.mentor)
        response = self.client.post(
            reverse("chat_new", args=[self.dojo.pk]),
            {
                "action": "channel",
                "title": "#Saturday crew",
                "description": "Who does what",
                "members": [self.third.pk],
            },
        )
        channel = Conversation.objects.get(kind=Conversation.TEAM_CHANNEL, follows=Conversation.MANUAL)
        self.assertRedirects(response, reverse("chat_conversation", args=[channel.pk]))
        self.assertEqual(channel.title, "Saturday crew")
        self.assertEqual(set(services.members(channel)), {self.mentor, self.third})
        info = reverse("chat_info", args=[channel.pk])
        self.client.post(info, {"action": "add", "members": [self.champion.pk]})
        self.assertIn(self.champion, services.members(channel))
        # A member who isn't its admin can't change it, but can leave.
        self.client.force_login(self.third)
        self.client.post(info, {"action": "remove", "user": self.champion.pk})
        self.assertIn(self.champion, services.members(channel))
        self.client.post(info, {"action": "leave"})
        self.assertNotIn(self.third, services.members(channel))
        self.assertEqual(self.client.get(reverse("chat_conversation", args=[channel.pk])).status_code, 404)

    def test_team_cant_be_left(self):
        team = services.team_channel(self.dojo)
        with self.assertRaises(ConversationError):
            services.leave(team, self.mentor)

    def test_writing_in_a_team_chat(self):
        direct = services.start_direct(self.dojo, self.mentor, [self.third])
        message = services.write(direct, self.mentor, "Can you bring the cables?", side=Side.TEAM)
        self.assertFalse(message.first_contact)
        direct.refresh_from_db()
        self.assertFalse(direct.needs_answer)
        self.assertEqual(list(Delivery.objects.values_list("user", flat=True)), [self.third.pk])
        self.assertTrue(Notification.objects.filter(recipient=self.third, dojo=self.dojo).exists())
        with self.assertRaises(ConversationError):
            services.write(direct, self.mentor, "x", side=Side.TEAM, about_ninja=self.ninja)

    def test_a_channel_doesnt_ring_the_bell_but_mails(self):
        call_command("load_mail_templates", stdout=StringIO())
        team = services.team_channel(self.dojo)
        services.write(team, self.mentor, "Who brings the cords?", side=Side.TEAM)
        self.assertFalse(Notification.objects.exists())
        self.assertEqual(announce.announce_due(now=timezone.now() + timedelta(minutes=11)), 2)
        mail = EmailMessage.objects.filter(user=self.third).get()
        self.assertEqual(mail.template_key, "chat_team_messages")
        self.assertIn("#team", mail.subject)

    def test_the_list_shows_channels_and_direct_messages(self):
        direct = services.start_direct(self.dojo, self.mentor, [self.third])
        services.write(direct, self.third, "Hi", side=Side.TEAM)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_home"))
        rows = response.context["rows"]
        self.assertEqual([row.title for row in rows["channels"]], ["#team"])
        self.assertEqual([row.title for row in rows["direct"]], ["Cas"])
        self.assertTrue(rows["direct"][0].unread)
        self.assertEqual(services.unread_counts(self.mentor)["team"], 1)
        self.client.force_login(self.parent)
        rows = self.client.get(reverse("chat_home")).context["rows"]
        self.assertEqual((rows["channels"], rows["direct"]), ([], []))

    def test_read_by_counts_in_a_channel(self):
        team = services.team_channel(self.dojo)
        message = services.write(team, self.mentor, "Hello team", side=Side.TEAM)
        services.mark_read(team, self.third, Side.TEAM)
        self.client.force_login(self.mentor)
        bubble = self.client.get(reverse("chat_conversation", args=[team.pk])).context["bubbles"][-1]
        self.assertEqual(
            (bubble.message, bubble.read_count, bubble.reader_total, bubble.tick), (message, 1, 2, "read")
        )

    def test_the_authors_export_holds_their_team_messages(self):
        from privacy.export import export_person

        direct = services.start_direct(self.dojo, self.mentor, [self.third])
        services.write(direct, self.mentor, "My own words", side=Side.TEAM)
        self.assertIn("My own words", str(export_person(self.mentor)))
        self.assertNotIn("My own words", str(export_person(self.parent)))

    def test_retention_removes_a_past_sessions_channel(self):
        from privacy.retention import remove_old_messages

        event = Event.objects.create(
            name="Ages ago",
            dojo=self.dojo,
            status=Event.CLOSED,
            places=10,
            start_time=timezone.now() - timedelta(days=100),
            end_time=timezone.now() - timedelta(days=100, hours=-2),
        )
        channel = services.session_channel(event)
        team = services.team_channel(self.dojo)
        remove_old_messages()
        self.assertFalse(Conversation.objects.filter(pk=channel.pk).exists())
        self.assertTrue(Conversation.objects.filter(pk=team.pk).exists())


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS, MESSAGES_MAIL_DELAY_MINUTES=10)
class TeamToolsTests(ChatTestMixin, TestCase):
    """Phase 2: threads, mentions and pins in team chats."""

    def setUp(self):
        super().setUp()
        self.team = services.team_channel(self.dojo)

    def test_a_thread_reply_stays_out_of_the_chat_unless_sent_there_too(self):
        root = services.write(self.team, self.mentor, "Who brings cables?", side=Side.TEAM)
        services.write(self.team, self.champion, "Me", side=Side.TEAM, thread_root=root)
        also = services.write(
            self.team, self.champion, "And the beamer", side=Side.TEAM, thread_root=root, also_to_channel=True
        )
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[self.team.pk]))
        shown = [bubble.message for bubble in response.context["bubbles"]]
        self.assertEqual(shown, [root, also])
        self.assertEqual(response.context["bubbles"][0].reply_count, 2)
        self.assertContains(response, "2 replies")
        thread = self.client.get(reverse("chat_thread", args=[self.team.pk, root.pk]))
        self.assertEqual(len(thread.context["bubbles"]), 3)

    def test_answering_in_a_thread_from_the_page(self):
        root = services.write(self.team, self.mentor, "Question", side=Side.TEAM)
        self.client.force_login(self.champion)
        response = self.client.post(
            reverse("chat_send", args=[self.team.pk]), {"body": "Answer", "thread_root": root.pk}
        )
        self.assertRedirects(
            response, reverse("chat_thread", args=[self.team.pk, root.pk]) + "#latest", fetch_redirect_response=False
        )
        self.assertEqual(Message.objects.get(body="Answer").thread_root, root)

    def test_threads_are_for_team_chats_only(self):
        chat = self.family_chat()
        root = services.write(chat, self.parent, "Hi", side=Side.FAMILY)
        with self.assertRaises(ConversationError):
            services.write(chat, self.mentor, "x", side=Side.TEAM, thread_root=root)
        team_root = services.write(self.team, self.mentor, "Root", side=Side.TEAM)
        reply = services.write(self.team, self.mentor, "Reply", side=Side.TEAM, thread_root=team_root)
        with self.assertRaises(ConversationError):
            services.write(self.team, self.mentor, "Nested", side=Side.TEAM, thread_root=reply)

    def test_a_mention_by_first_name_tells_them(self):
        message = services.write(self.team, self.champion, "@bram can you open the room?", side=Side.TEAM)
        self.assertEqual(list(message.mentions.values_list("user", flat=True)), [self.mentor.pk])
        self.assertTrue(Notification.objects.filter(recipient=self.mentor, dojo=self.dojo).exists())
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[self.team.pk]))
        self.assertContains(response, '<span class="cd-chat__mention">@bram</span>')

    def test_a_mention_reaches_them_in_a_muted_chat(self):
        call_command("load_mail_templates", stdout=StringIO())
        services.mute(self.team, self.mentor, Side.TEAM, "always")
        services.write(self.team, self.champion, "Hello all", side=Side.TEAM)
        services.write(self.team, self.champion, "@Bram one for you", side=Side.TEAM)
        announce.announce_due(now=timezone.now() + timedelta(minutes=11))
        self.assertTrue(EmailMessage.objects.filter(user=self.mentor).exists())

    def test_at_channel_in_team_is_the_champions(self):
        with self.assertRaises(ConversationError):
            services.write(self.team, self.mentor, "@channel listen up", side=Side.TEAM)
        message = services.write(self.team, self.champion, "@channel listen up", side=Side.TEAM)
        self.assertEqual(list(message.mentions.values_list("user", flat=True)), [self.mentor.pk])
        crew = services.create_channel(self.dojo, self.mentor, "crew", [self.champion])
        self.assertEqual(
            list(
                services.write(crew, self.mentor, "@channel hi", side=Side.TEAM).mentions.values_list(
                    "user", flat=True
                )
            ),
            [self.champion.pk],
        )

    def test_message_text_is_escaped(self):
        services.write(self.team, self.mentor, "<script>alert(1)</script> @Anna", side=Side.TEAM)
        self.client.force_login(self.champion)
        response = self.client.get(reverse("chat_conversation", args=[self.team.pk]))
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, "&lt;script&gt;")

    def test_pins(self):
        messages = [services.write(self.team, self.mentor, f"Note {n}", side=Side.TEAM) for n in range(4)]
        self.client.force_login(self.mentor)
        for message in messages[:3]:
            self.client.post(reverse("chat_message_pin", args=[message.pk]))
        response = self.client.get(reverse("chat_conversation", args=[self.team.pk]))
        self.assertEqual(len(response.context["pinned"]), 3)
        with self.assertRaises(ConversationError):
            services.pin(messages[3], self.mentor)
        self.assertFalse(services.pin(messages[0], self.mentor))
        with self.assertRaises(ConversationError):
            services.pin(services.write(self.family_chat(), self.parent, "x", side=Side.FAMILY), self.parent)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class PollTests(ChatTestMixin, TestCase):
    """Phase 2: polls in team chats, and "who's available?" for a session."""

    def setUp(self):
        super().setUp()
        self.team = services.team_channel(self.dojo)
        self.event = Event.objects.create(
            name="Saturday",
            dojo=self.dojo,
            status=Event.OPEN,
            places=10,
            start_time=timezone.now() + timedelta(days=3),
            end_time=timezone.now() + timedelta(days=3, hours=2),
        )

    def test_a_poll_from_the_page(self):
        self.client.force_login(self.mentor)
        response = self.client.post(
            reverse("chat_poll_new", args=[self.team.pk]),
            {"action": "poll", "question": "Pizza or pasta?", "options": "Pizza\nPasta\nPizza\n", "closes": "1"},
        )
        message = Message.objects.get(body="Pizza or pasta?")
        self.assertRedirects(
            response,
            reverse("chat_conversation", args=[self.team.pk]) + f"#message-{message.pk}",
            fetch_redirect_response=False,
        )
        self.assertEqual(list(message.poll.options.values_list("text", flat=True)), ["Pizza", "Pasta"])
        self.assertIsNotNone(message.poll.closes_at)

    def test_a_poll_needs_two_to_ten_answers_and_a_team_chat(self):
        with self.assertRaises(ConversationError):
            services.create_poll(self.team, self.mentor, "Q?", ["Only one"])
        with self.assertRaises(ConversationError):
            services.create_poll(self.team, self.mentor, "Q?", [str(n) for n in range(11)])
        with self.assertRaises(ConversationError):
            services.create_poll(self.family_chat(), self.mentor, "Q?", ["a", "b"])

    def test_voting_one_answer_and_changing_it(self):
        poll = services.create_poll(self.team, self.mentor, "Q?", ["a", "b"]).poll
        a, b = poll.options.all()
        self.client.force_login(self.champion)
        self.client.post(reverse("chat_poll_vote", args=[poll.pk]), {"option": [a.pk]})
        self.client.post(reverse("chat_poll_vote", args=[poll.pk]), {"option": [b.pk]})
        self.assertEqual(list(PollVote.objects.values_list("option", flat=True)), [b.pk])
        with self.assertRaises(ConversationError):
            services.vote(poll, self.champion, [a.pk, b.pk])

    def test_several_answers_and_a_closed_poll(self):
        poll = services.create_poll(self.team, self.mentor, "Q?", ["a", "b", "c"], multiple=True).poll
        ids = list(poll.options.values_list("pk", flat=True))
        services.vote(poll, self.champion, ids[:2])
        self.assertEqual(PollVote.objects.count(), 2)
        poll.closes_at = timezone.now() - timedelta(minutes=1)
        poll.save()
        with self.assertRaises(ConversationError):
            services.vote(poll, self.mentor, ids[:1])

    def test_results_show_names_unless_anonymous(self):
        named = services.create_poll(self.team, self.mentor, "Named?", ["yes", "no"]).poll
        hidden = services.create_poll(self.team, self.mentor, "Hidden?", ["yes", "no"], anonymous=True).poll
        services.vote(named, self.champion, [named.options.first().pk])
        services.vote(hidden, self.champion, [hidden.options.first().pk])
        self.client.force_login(self.mentor)
        bubbles = {
            b.message.body: b
            for b in self.client.get(reverse("chat_conversation", args=[self.team.pk])).context["bubbles"]
        }
        self.assertEqual(bubbles["Named?"].poll.options[0].voters, [self.champion.team_name])
        self.assertEqual(
            (bubbles["Hidden?"].poll.options[0].count, bubbles["Hidden?"].poll.options[0].voters), (1, [])
        )

    def test_whos_available_puts_the_yes_answers_on_the_team(self):
        self.client.force_login(self.champion)
        self.client.post(
            reverse("chat_poll_new", args=[self.team.pk]), {"action": "availability", "event": self.event.pk}
        )
        poll = Poll.objects.get(event=self.event)
        yes = poll.options.get(availability=PollOption.YES)
        maybe = poll.options.get(availability=PollOption.MAYBE)
        services.vote(poll, self.mentor, [yes.pk])
        services.vote(poll, self.champion, [maybe.pk])
        response = self.client.get(reverse("chat_conversation", args=[self.team.pk]))
        self.assertEqual(response.context["bubbles"][-1].poll.yes_not_on_team, 1)
        self.client.post(reverse("chat_poll_add_team", args=[poll.pk]))
        self.assertEqual(list(self.event.team.values_list("user", flat=True)), [self.mentor.pk])

    def test_only_someone_who_manages_sessions_changes_the_team(self):
        from dojos import access as dojo_access

        poll = services.create_availability_poll(self.team, self.champion, self.event).poll
        services.vote(poll, self.mentor, [poll.options.get(availability=PollOption.YES).pk])
        caps = dojo_access.ROLE_CAPABILITIES["mentor"]
        with patch.dict(dojo_access.ROLE_CAPABILITIES, {"mentor": caps - {dojo_access.MANAGE_EVENTS}}):
            with self.assertRaises(ConversationError):
                services.add_yes_to_team(poll, self.mentor)
        self.assertEqual(services.add_yes_to_team(poll, self.mentor), 1)
        self.assertEqual(services.add_yes_to_team(poll, self.mentor), 0)

    def test_a_past_session_cant_be_polled(self):
        past = Event.objects.create(
            name="Past",
            dojo=self.dojo,
            status=Event.CLOSED,
            places=10,
            start_time=timezone.now() - timedelta(days=3),
            end_time=timezone.now() - timedelta(days=3, hours=-2),
        )
        with self.assertRaises(ConversationError):
            services.create_availability_poll(self.team, self.champion, past)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class ScheduledAndSavedTests(ChatTestMixin, TestCase):
    """Phase 2: sending later, saving messages and reminders, in team chats."""

    def setUp(self):
        super().setUp()
        self.team = services.team_channel(self.dojo)
        self.later = timezone.now() + timedelta(hours=2)

    def test_a_scheduled_message_stays_hidden_until_it_goes_out(self):
        message = services.write(self.team, self.mentor, "Doors open soon", side=Side.TEAM, send_at=self.later)
        self.assertFalse(Delivery.objects.exists())
        self.client.force_login(self.champion)
        response = self.client.get(reverse("chat_conversation", args=[self.team.pk]))
        self.assertNotContains(response, "Doors open soon")
        self.assertEqual(services.unread_counts(self.champion)["team"], 0)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[self.team.pk]))
        self.assertEqual(response.context["scheduled"], [message])
        self.assertEqual(services.publish_due(), 0)
        self.assertEqual(services.publish_due(now=self.later + timedelta(minutes=1)), 1)
        message.refresh_from_db()
        self.assertIsNone(message.send_at)
        self.assertEqual(list(Delivery.objects.values_list("user", flat=True)), [self.champion.pk])
        self.client.force_login(self.champion)
        self.assertContains(self.client.get(reverse("chat_conversation", args=[self.team.pk])), "Doors open soon")

    def test_send_later_from_the_page_and_cancel(self):
        self.client.force_login(self.mentor)
        response = self.client.post(
            reverse("chat_send", args=[self.team.pk]),
            {"body": "Later", "send_at": self.later.strftime("%Y-%m-%dT%H:%M")},
        )
        self.assertRedirects(
            response, reverse("chat_conversation", args=[self.team.pk]), fetch_redirect_response=False
        )
        message = Message.objects.get(body="Later")
        self.assertIsNotNone(message.send_at)
        self.client.force_login(self.champion)
        self.client.post(reverse("chat_message_cancel", args=[message.pk]))
        self.assertTrue(Message.objects.filter(pk=message.pk).exists())
        self.client.force_login(self.mentor)
        self.client.post(reverse("chat_message_cancel", args=[message.pk]))
        self.assertFalse(Message.objects.filter(pk=message.pk).exists())

    def test_sending_later_is_for_team_chats_and_within_sixty_days(self):
        with self.assertRaises(ConversationError):
            services.write(self.family_chat(), self.mentor, "x", side=Side.TEAM, send_at=self.later)
        with self.assertRaises(ConversationError):
            services.write(self.team, self.mentor, "x", side=Side.TEAM, send_at=timezone.now() + timedelta(days=61))
        with self.assertRaises(ConversationError):
            services.write(self.team, self.mentor, "x", side=Side.TEAM, send_at=timezone.now())

    def test_a_scheduled_message_of_someone_who_left_is_dropped(self):
        message = services.write(self.team, self.mentor, "Bye", side=Side.TEAM, send_at=self.later)
        with self.captureOnCommitCallbacks(execute=True):
            membership = self.dojo.memberships.get(user=self.mentor)
            membership.status = "dormant"
            membership.save()
        services.publish_due(now=self.later + timedelta(minutes=1))
        self.assertFalse(Message.objects.filter(pk=message.pk).exists())

    def test_save_and_remind(self):
        message = services.write(self.team, self.champion, "Buy stickers", side=Side.TEAM)
        self.client.force_login(self.mentor)
        self.client.post(reverse("chat_message_save", args=[message.pk]))
        self.assertTrue(SavedMessage.objects.filter(user=self.mentor, message=message).exists())
        self.assertContains(self.client.get(reverse("chat_saved")), "Buy stickers")
        self.client.post(reverse("chat_message_save", args=[message.pk]), {"remind": "hour"})
        saved = SavedMessage.objects.get(user=self.mentor, message=message)
        self.assertIsNotNone(saved.remind_at)
        self.assertEqual(services.send_reminders(), 0)
        self.assertEqual(services.send_reminders(now=timezone.now() + timedelta(hours=2)), 1)
        self.assertTrue(Notification.objects.filter(recipient=self.mentor, dojo=self.dojo).exists())
        self.assertEqual(services.send_reminders(now=timezone.now() + timedelta(hours=3)), 0)

    def test_saving_is_for_team_chats(self):
        message = services.write(self.family_chat(), self.parent, "Hi", side=Side.FAMILY)
        with self.assertRaises(ConversationError):
            services.toggle_save(message, self.mentor)

    def test_in_a_team_chat_only_your_own_messages_can_be_deleted(self):
        message = services.write(self.team, self.champion, "Mine", side=Side.TEAM)
        with self.assertRaises(ConversationError):
            services.delete(message, self.mentor, Side.TEAM)
        family_message = services.write(self.family_chat(), self.parent, "Hi", side=Side.FAMILY)
        self.assertEqual(services.delete(family_message, self.mentor, Side.TEAM).deleted_by, Message.DOJO)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS, SITE_URL="https://coolregistration.localhost")
class FilesAndTextTests(ChatTestMixin, TestCase):
    """Phase 2: files in team chats, formatting, links and previews."""

    def setUp(self):
        super().setUp()
        import tempfile

        from django.core.files.storage import FileSystemStorage

        self.team = services.team_channel(self.dojo)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        field = Attachment._meta.get_field("file")
        original = field.storage
        field.storage = FileSystemStorage(location=self.folder.name, base_url=None)
        self.addCleanup(setattr, field, "storage", original)

    def jpeg_with_gps(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        exif = Image.Exif()
        exif[0x8825] = {2: (51.0, 3.0, 0.0)}  # GPSInfo: a latitude
        out = BytesIO()
        Image.new("RGB", (40, 30), "red").save(out, "JPEG", exif=exif)
        return SimpleUploadedFile("photo.jpg", out.getvalue(), content_type="image/jpeg")

    def test_an_image_is_kept_without_its_metadata(self):
        from PIL import Image

        message = services.write(self.team, self.mentor, "", side=Side.TEAM, attachment=self.jpeg_with_gps())
        attachment = message.attachments.get()
        self.assertEqual((attachment.content_type, attachment.name), ("image/jpeg", "photo.jpg"))
        with attachment.file.open("rb") as stored, Image.open(stored) as image:
            self.assertEqual(dict(image.getexif()), {})

    def test_a_pdf_from_the_page_and_who_may_open_it(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        direct = services.start_direct(self.dojo, self.mentor, [self.champion])
        self.client.force_login(self.mentor)
        self.client.post(
            reverse("chat_send", args=[direct.pk]),
            {
                "body": "The floor plan",
                "attachment": SimpleUploadedFile("plan.pdf", b"%PDF-1.4 test", "application/pdf"),
            },
        )
        attachment = Attachment.objects.get()
        url = reverse("chat_file", args=[attachment.pk])
        response = self.client.get(url)
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "application/pdf"))
        self.assertIn("attachment", response["Content-Disposition"])
        other = make_mentor(username="other", email="o@example.com")
        add_member(self.dojo, other)
        self.client.force_login(other)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_files_only_in_team_chats_and_only_pdf_jpeg_png(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        with self.assertRaises(ConversationError):
            services.write(
                self.family_chat(),
                self.mentor,
                "x",
                side=Side.TEAM,
                attachment=SimpleUploadedFile("a.pdf", b"%PDF-1.4", "application/pdf"),
            )
        self.client.force_login(self.mentor)
        response = self.client.post(
            reverse("chat_send", args=[self.team.pk]),
            {"body": "", "attachment": SimpleUploadedFile("evil.html", b"<script>", "text/html")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Attachment.objects.exists())

    def test_deleting_the_message_deletes_its_file(self):
        message = services.write(self.team, self.mentor, "", side=Side.TEAM, attachment=self.jpeg_with_gps())
        attachment = message.attachments.get()
        storage, name = attachment.file.storage, attachment.file.name
        with self.captureOnCommitCallbacks(execute=True):
            services.delete(message, self.mentor, Side.TEAM)
        self.assertFalse(Attachment.objects.exists())
        self.assertFalse(storage.exists(name))

    def test_formatting_and_links_in_a_team_chat(self):
        services.write(
            self.team, self.mentor, "*Bold* and _soft_ and `code` at https://example.com/a_b.", side=Side.TEAM
        )
        self.client.force_login(self.champion)
        response = self.client.get(reverse("chat_conversation", args=[self.team.pk]))
        self.assertContains(response, "<strong>Bold</strong>")
        self.assertContains(response, "<em>soft</em>")
        self.assertContains(response, "<code>code</code>")
        self.assertContains(
            response, '<a href="https://example.com/a_b" target="_blank" rel="noopener noreferrer nofollow">'
        )

    def test_in_a_chat_with_a_family_other_sites_go_through_a_warning(self):
        chat = self.family_chat()
        event = Event.objects.create(
            name="Saturday",
            dojo=self.dojo,
            status=Event.OPEN,
            places=10,
            start_time=timezone.now() + timedelta(days=3),
            end_time=timezone.now() + timedelta(days=3, hours=2),
        )
        own = f"https://coolregistration.localhost/events/{event.pk}/"
        services.write(chat, self.mentor, f"See {own} or https://evil.example/login *not bold*", side=Side.TEAM)
        self.client.force_login(self.parent)
        response = self.client.get(reverse("chat_conversation", args=[chat.pk]))
        self.assertContains(response, f'<a href="{own}">')
        self.assertContains(response, reverse("chat_leaving") + "?to=https%3A%2F%2Fevil.example%2Flogin")
        self.assertNotContains(response, "<strong>not bold</strong>")
        self.assertEqual(response.context["bubbles"][-1].previews[0]["title"], "Saturday")
        leaving = self.client.get(reverse("chat_leaving") + "?to=https%3A%2F%2Fevil.example%2Flogin")
        self.assertContains(leaving, "evil.example")
        self.assertEqual(self.client.get(reverse("chat_leaving") + "?to=javascript%3Aalert(1)").status_code, 404)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS, MESSAGES_MAIL_DELAY_MINUTES=10)
class AnnouncementTests(ChatTestMixin, TestCase):
    """Phase 3: Announcements and announcement groups. Only the team posts;
    families read, answer privately in their own chat, and never see each
    other."""

    def setUp(self):
        super().setUp()
        self.other_parent, self.other_child = make_family("other", dojo=self.dojo, child="Lou")
        self.event = Event.objects.create(
            name="Saturday",
            dojo=self.dojo,
            status=Event.OPEN,
            places=10,
            start_time=timezone.now() + timedelta(days=3),
            end_time=timezone.now() + timedelta(days=3, hours=2),
        )

    def test_a_family_reading_announcements_tells_the_team_not_the_other_families(self):
        """Read receipts go to the other side only (CAPACITY.md: one live
        update per family made the page slow at scale)."""
        announcements = services.announcements(self.dojo)
        services.write(announcements, self.champion, "Doors open at 13:30", side=Side.TEAM)
        services.sync_members(announcements)
        self.assertTrue(announcements.participants.filter(user=self.other_parent).exists())
        with mock.patch.object(services.live, "_broadcast") as broadcast, self.captureOnCommitCallbacks(execute=True):
            services.mark_read(announcements, self.parent, Side.FAMILY)
        readers = set(broadcast.call_args.args[2])
        self.assertIn(self.champion.pk, readers)
        self.assertNotIn(self.other_parent.pk, readers)

    def test_live_updates_go_out_in_one_trip(self):
        layer = mock.Mock()
        layer.group_send = mock.AsyncMock()
        with mock.patch.object(services.live, "get_channel_layer", return_value=layer):
            services._broadcast(1, 2, [self.parent.pk, self.other_parent.pk, self.parent.pk], new=True)
        self.assertEqual(
            sorted(call.args[0] for call in layer.group_send.await_args_list),
            sorted([f"chat_user_{self.parent.pk}", f"chat_user_{self.other_parent.pk}"]),
        )

    def test_a_family_finds_its_dojos_announcements(self):
        self.client.force_login(self.parent)
        rows = self.client.get(reverse("chat_home")).context["rows"]
        self.assertEqual([row.title for row in rows["family_groups"]], ["Announcements"])
        announcements = rows["family_groups"][0].conversation
        self.assertIn(self.parent, services.group_families(announcements))

    def _antwerp_session(self, days=2, name="Antwerp Saturday"):
        other = Dojo.objects.filter(name="Antwerp").first() or make_dojo(
            "Antwerp", champion=make_champion(username="other_champ")
        )
        return Event.objects.create(
            name=name,
            dojo=other,
            status=Event.OPEN,
            places=10,
            start_time=timezone.now() + timedelta(days=days),
            end_time=timezone.now() + timedelta(days=days, hours=2),
        )

    def _listed_dojos(self):
        rows = self.client.get(reverse("chat_home")).context["rows"]
        return sorted(row.conversation.dojo.name for row in rows["family_groups"])

    def test_a_sign_up_elsewhere_brings_that_dojos_announcements_and_they_stay(self):
        session = self._antwerp_session()
        other = session.dojo
        Registration.objects.create(event=session, ninja=self.ninja, waiting_list=False, position=1)
        self.client.force_login(self.parent)
        self.assertEqual(self._listed_dojos(), ["Antwerp", "Ghent"])
        # The session is over: the chat stays, on the page and when the dojo posts.
        Event.objects.filter(pk=session.pk).update(
            start_time=timezone.now() - timedelta(days=3), end_time=timezone.now() - timedelta(days=3, hours=-2)
        )
        self.assertEqual(self._listed_dojos(), ["Antwerp", "Ghent"])
        announcements = services.announcements(other)
        services.write(announcements, other.champion, "Doors open at 13:30", side=Side.TEAM)
        self.assertTrue(Delivery.objects.filter(user=self.parent, message__conversation=announcements).exists())
        # Giving the place back doesn't take the chat away either.
        Registration.objects.filter(event=session).delete()
        RegistrationCancellation.objects.create(ninja=self.ninja, event=session, was_waitlisted=False)
        services.sync_members(announcements)
        self.assertEqual(self._listed_dojos(), ["Antwerp", "Ghent"])

    def test_a_removed_chat_comes_back_with_a_new_sign_up(self):
        session = self._antwerp_session()
        other = session.dojo
        Registration.objects.create(event=session, ninja=self.ninja, waiting_list=False, position=1)
        self.client.force_login(self.parent)
        self.assertEqual(self._listed_dojos(), ["Antwerp", "Ghent"])
        announcements = services.announcements(other)
        response = self.client.post(reverse("chat_leave", args=[announcements.pk]))
        self.assertRedirects(response, reverse("chat_home"))
        # Still signed up for that session: removed is removed.
        self.assertEqual(self._listed_dojos(), ["Ghent"])
        services.write(announcements, other.champion, "Doors open at 13:30", side=Side.TEAM)
        self.assertNotIn(self.parent, services.group_families(announcements))
        # A new sign-up there brings it back.
        later = self._antwerp_session(days=9, name="Antwerp later")
        Registration.objects.create(event=later, ninja=self.ninja, waiting_list=False, position=1)
        self.assertEqual(self._listed_dojos(), ["Antwerp", "Ghent"])
        # Also when the dojo posts before the family opens its chats.
        self.client.post(reverse("chat_leave", args=[announcements.pk]))
        third = self._antwerp_session(days=16, name="Antwerp third")
        Registration.objects.create(event=third, ninja=self.ninja, waiting_list=True, position=1)
        services.sync_members(announcements)
        self.assertIn(self.parent, services.group_families(announcements))

    def test_a_cancelled_session_brings_no_announcements(self):
        session = self._antwerp_session()
        Event.objects.filter(pk=session.pk).update(status=Event.CANCELLED)
        Registration.objects.create(event=session, ninja=self.ninja, waiting_list=False, position=1)
        self.client.force_login(self.parent)
        self.assertEqual(self._listed_dojos(), ["Ghent"])

    def test_a_family_no_longer_linked_to_the_dojo_leaves(self):
        announcements = services.announcements(self.dojo)
        services.sync_members(announcements)
        self.assertIn(self.parent, services.group_families(announcements))
        Guardianship.objects.filter(guardian=self.parent).delete()
        services.sync_members(announcements)
        self.assertNotIn(self.parent, services.group_families(announcements))

    def test_a_family_that_removed_announcements_stays_out(self):
        announcements = services.announcements(self.dojo)
        services.leave(announcements, self.parent, Side.FAMILY)
        self.client.force_login(self.parent)
        self.assertEqual(self._listed_dojos(), [])
        services.sync_members(announcements)
        self.assertNotIn(self.parent, services.group_families(announcements))

    def test_only_the_team_posts_and_families_get_it_as_dojo_news(self):
        call_command("load_mail_templates", stdout=StringIO())
        announcements = services.announcements(self.dojo)
        self.assertEqual(set(services.group_families(announcements)), {self.parent, self.other_parent})
        with self.assertRaises(ConversationError):
            services.write(announcements, self.parent, "Hi all", side=Side.FAMILY)
        from mailing.preferences import set_dojo_mute

        set_dojo_mute(self.other_parent, self.dojo, True, source="preferences")
        services.write(announcements, self.mentor, "Doors open at 13:30", side=Side.TEAM)
        announce.announce_due(now=timezone.now() + timedelta(minutes=11))
        mails = {m.user: m for m in EmailMessage.objects.filter(template_key="chat_announcements")}
        self.assertEqual(mails[self.parent].category, MailCategory.DOJO_NEWS)
        self.assertEqual(mails[self.parent].status, EmailMessage.Status.PENDING)
        self.assertEqual(mails[self.other_parent].status, EmailMessage.Status.SUPPRESSED)

    @override_settings(MESSAGES_ANNOUNCEMENTS_PER_DAY=2)
    def test_announcements_a_day_are_limited(self):
        announcements = services.announcements(self.dojo)
        services.write(announcements, self.mentor, "One", side=Side.TEAM)
        services.write(announcements, self.mentor, "Two", side=Side.TEAM)
        with self.assertRaises(ConversationError):
            services.write(announcements, self.mentor, "Three", side=Side.TEAM)

    def test_the_family_page_has_no_box_and_no_names(self):
        announcements = services.announcements(self.dojo)
        message = services.write(announcements, self.mentor, "News", side=Side.TEAM)
        services.react(message, self.other_parent, "👍")
        self.client.force_login(self.parent)
        response = self.client.get(reverse("chat_conversation", args=[announcements.pk]))
        self.assertFalse(response.context["can_post"])
        self.assertNotContains(response, 'id="chat-compose"')
        bubble = response.context["bubbles"][-1]
        self.assertEqual((bubble.reactions[0][1], bubble.reacted_by), (1, {}))
        self.assertNotContains(response, "Other Peeters")
        self.assertEqual(self.client.get(reverse("chat_info", args=[announcements.pk])).status_code, 404)

    def test_reply_privately(self):
        announcements = services.announcements(self.dojo)
        message = services.write(announcements, self.mentor, "Who needs a laptop?", side=Side.TEAM)
        self.client.force_login(self.parent)
        response = self.client.get(reverse("chat_with_dojo", args=[self.dojo.pk]) + f"?answers={message.pk}")
        chat = Conversation.objects.get(dojo=self.dojo, family=self.parent, kind=Conversation.DOJO_CHAT)
        self.assertRedirects(
            response,
            reverse("chat_conversation", args=[chat.pk]) + f"?answers={message.pk}",
            fetch_redirect_response=False,
        )
        self.client.post(reverse("chat_send", args=[chat.pk]), {"body": "We do!", "answers": message.pk})
        answer = Message.objects.get(body="We do!")
        self.assertEqual((answer.conversation, answer.answers), (chat, message))
        self.client.force_login(self.mentor)
        bubble = self.client.get(reverse("chat_conversation", args=[announcements.pk])).context["bubbles"][-1]
        self.assertEqual(bubble.answers_count, 1)
        with self.assertRaises(ConversationError):
            services.write(chat, self.other_parent, "Not mine", side=Side.FAMILY, answers=message)

    def test_leaving_keeps_a_family_out(self):
        announcements = services.announcements(self.dojo)
        self.client.force_login(self.parent)
        self.client.post(reverse("chat_leave", args=[announcements.pk]))
        services.sync_members(announcements)
        self.assertNotIn(self.parent, services.group_families(announcements))
        self.assertEqual(self.client.get(reverse("chat_conversation", args=[announcements.pk])).status_code, 404)

    def test_a_sessions_families_follow_its_bookings(self):
        Registration.objects.create(event=self.event, ninja=self.ninja, waiting_list=False, position=1)
        Registration.objects.create(event=self.event, ninja=self.other_child, waiting_list=True, position=2)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_session_families", args=[self.dojo.pk, self.event.pk]))
        group = Conversation.objects.get(follows=Conversation.SESSION_FAMILIES, include_waiting=False)
        self.assertRedirects(response, reverse("chat_conversation", args=[group.pk]))
        self.assertEqual(set(services.group_families(group)), {self.parent})
        with_waiting = services.session_families_group(self.event, include_waiting=True)
        self.assertEqual(set(services.group_families(with_waiting)), {self.parent, self.other_parent})
        services.write(group, self.mentor, "See you Saturday", side=Side.TEAM)
        self.assertEqual(list(Delivery.objects.values_list("user", flat=True)), [self.parent.pk])

    def test_a_picked_group_and_its_limits(self):
        self.client.force_login(self.mentor)
        self.client.post(
            reverse("chat_new", args=[self.dojo.pk]),
            {"action": "group", "title": "Scratch group", "children": [self.ninja.pk, self.other_child.pk]},
        )
        group = Conversation.objects.get(kind=Conversation.ANNOUNCEMENT_GROUP, follows=Conversation.MANUAL)
        self.assertEqual(set(services.group_families(group)), {self.parent, self.other_parent})
        with patch.object(services.team, "MAX_GROUP_FAMILIES", 1):
            with self.assertRaises(ConversationError):
                services.create_group(self.dojo, self.mentor, "Too big", [self.ninja, self.other_child])
        stranger, stranger_child = make_family("stranger")
        with self.assertRaises(ConversationError):
            services.create_group(self.dojo, self.mentor, "Not ours", [stranger_child])
        with self.assertRaises(ConversationError):
            services.write(group, self.mentor, "About Emma", side=Side.TEAM, about_ninja=self.ninja)

    @override_settings(MESSAGES_TEAM_FIRST_PER_DAY=1)
    def test_a_picked_group_counts_families_written_to_first(self):
        group = services.create_group(self.dojo, self.mentor, "Both", [self.ninja, self.other_child])
        with self.assertRaises(ConversationError):
            services.write(group, self.mentor, "Hello both", side=Side.TEAM)
        services.write(services.announcements(self.dojo), self.mentor, "News", side=Side.TEAM)
        # Both heard from the dojo now (Announcements): no longer a first contact.
        services.write(group, self.mentor, "Hello both", side=Side.TEAM)

    def test_the_team_sees_who_was_told(self):
        call_command("load_mail_templates", stdout=StringIO())
        group = services.create_group(self.dojo, self.mentor, "Both", [self.ninja, self.other_child])
        message = services.write(group, self.mentor, "Hello both", side=Side.TEAM)
        announce.announce_due(now=timezone.now() + timedelta(minutes=11))
        services.mark_read(group, self.parent, Side.FAMILY)
        self.client.force_login(self.mentor)
        bubble = self.client.get(reverse("chat_conversation", args=[group.pk])).context["bubbles"][-1]
        self.assertEqual((bubble.group["told"], bubble.group["total"], bubble.group["read"]), (2, 2, 1))
        info = self.client.get(reverse("chat_message_info", args=[message.pk]))
        self.assertEqual(len(info.context["rows"]), 2)
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(reverse("chat_message_info", args=[message.pk])).status_code, 404)

    def test_retention_removes_a_past_sessions_families_group(self):
        from privacy.retention import remove_old_messages

        past = Event.objects.create(
            name="Ages ago",
            dojo=self.dojo,
            status=Event.CLOSED,
            places=10,
            start_time=timezone.now() - timedelta(days=100),
            end_time=timezone.now() - timedelta(days=100, hours=-2),
        )
        group = services.session_families_group(past)
        remove_old_messages()
        self.assertFalse(Conversation.objects.filter(pk=group.pk).exists())


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class SearchPinArchiveTests(ChatTestMixin, TestCase):
    """Phase 4: search, pinned and archived chats, chat info."""

    def test_search_finds_only_what_you_may_read(self):
        chat = self.family_chat()
        services.write(chat, self.parent, "Laptop question", side=Side.FAMILY)
        other, _child = make_family("other", dojo=self.dojo, child="Lou")
        other_chat = services.open_as_family(other, self.dojo)
        services.write(other_chat, other, "Laptop for Lou?", side=Side.FAMILY)
        direct = services.start_direct(self.dojo, self.champion, [make_and_add_mentor(self.dojo)])
        services.write(direct, self.champion, "Laptop budget", side=Side.TEAM)
        services.write(
            services.team_channel(self.dojo),
            self.mentor,
            "Laptop later",
            side=Side.TEAM,
            send_at=timezone.now() + timedelta(hours=1),
        )
        self.client.force_login(self.parent)
        found = [
            r["message"].body for r in self.client.get(reverse("chat_search"), {"q": "laptop"}).context["results"]
        ]
        self.assertEqual(found, ["Laptop question"])
        self.client.force_login(self.mentor)
        found = {
            r["message"].body for r in self.client.get(reverse("chat_search"), {"q": "LAPTOP"}).context["results"]
        }
        self.assertEqual(found, {"Laptop question", "Laptop for Lou?"})
        found = [
            r["message"].body
            for r in self.client.get(reverse("chat_search"), {"q": "laptop", "chat": chat.pk}).context["results"]
        ]
        self.assertEqual(found, ["Laptop question"])
        found = [
            r["message"].body for r in self.client.get(reverse("chat_search"), {"author": "other"}).context["results"]
        ]
        self.assertEqual(found, ["Laptop for Lou?"])

    def test_pin_and_archive(self):
        chat = self.family_chat()
        services.write(chat, self.parent, "Hi", side=Side.FAMILY)
        self.client.force_login(self.mentor)
        self.client.post(reverse("chat_pin_chat", args=[chat.pk]))
        rows = self.client.get(reverse("chat_home")).context["rows"]
        self.assertEqual([r.conversation for r in rows["pinned"]], [chat])
        self.assertEqual(rows["team"], [])
        self.client.post(reverse("chat_archive", args=[chat.pk]))
        rows = self.client.get(reverse("chat_home")).context["rows"]
        self.assertEqual(([r.conversation for r in rows["archived"]], rows["pinned"]), ([chat], []))
        services.write(chat, self.parent, "Still there?", side=Side.FAMILY)
        rows = self.client.get(reverse("chat_home")).context["rows"]
        self.assertEqual([r.conversation for r in rows["team"]], [chat])

    def test_at_most_three_pinned_chats(self):
        chats = [services.create_channel(self.dojo, self.mentor, f"c{n}", []) for n in range(4)]
        for chat in chats[:3]:
            services.pin_chat(chat, self.mentor, Side.TEAM)
        with self.assertRaises(ConversationError):
            services.pin_chat(chats[3], self.mentor, Side.TEAM)

    def test_chat_info_for_a_dojo_chat(self):
        chat = self.family_chat()
        self.client.force_login(self.parent)
        self.assertContains(self.client.get(reverse("chat_info", args=[chat.pk])), "whole team reads")
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_info", args=[chat.pk]))
        self.assertContains(response, self.ninja.full_name)
        self.assertContains(response, self.mentor.team_name)


def make_and_add_mentor(dojo):
    mentor = make_mentor(username="extra", email="extra@example.com")
    add_member(dojo, mentor)
    return mentor


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class MailTileTests(ChatTestMixin, TestCase):
    """Phase 5: the family's mails about the dojo as tiles in its dojo chat."""

    def mail(self, template_key="registration_confirmed", category="registration", status="sent", **fields):
        values = {
            "user": self.parent,
            "recipient": self.parent.email,
            "category": category,
            "template_key": template_key,
            "subject": "Booking confirmed: Saturday",
            "body": "Secret unsubscribe link https://x/unsubscribe/abc",
            "dojo": self.dojo,
            "status": status,
            "sent_at": timezone.now(),
        }
        values.update(fields)
        return EmailMessage.objects.create(**values)

    def test_a_booking_mail_records_its_dojo(self):
        from mailing.automated import booking_mail

        call_command("load_mail_templates", stdout=StringIO())
        event = Event.objects.create(
            name="Saturday",
            dojo=self.dojo,
            status=Event.OPEN,
            places=10,
            start_time=timezone.now() + timedelta(days=3),
            end_time=timezone.now() + timedelta(days=3, hours=2),
        )
        registration = Registration.objects.create(event=event, ninja=self.ninja, waiting_list=False, position=1)
        booking_mail(registration)
        self.assertEqual(EmailMessage.objects.get(user=self.parent).dojo, self.dojo)

    def test_both_sides_see_the_tile_never_the_text(self):
        chat = self.family_chat()
        services.write(chat, self.parent, "Thanks!", side=Side.FAMILY)
        self.mail()
        self.mail(subject="Hidden: not sent", status="suppressed")
        self.mail(template_key="password_reset", category="service", subject="Reset your password")
        self.mail(template_key="chat_messages", category="messages", subject="New message")
        for user in (self.parent, self.mentor):
            self.client.force_login(user)
            response = self.client.get(reverse("chat_conversation", args=[chat.pk]))
            tiles = [item for item in response.context["bubbles"] if item.is_mail]
            self.assertEqual([tile.mail.subject for tile in tiles], ["Booking confirmed: Saturday"], user)
            self.assertContains(response, "Booking confirmed")
            self.assertNotContains(response, "unsubscribe/abc")

    def test_a_bounced_mail_and_a_year_old_one(self):
        chat = self.family_chat()
        self.mail(status="bounced", subject="Reminder: Saturday", template_key="session_reminder", category="reminder")
        self.mail(subject="", body="", sent_at=timezone.now() - timedelta(days=400))
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[chat.pk]))
        tiles = [item for item in response.context["bubbles"] if item.is_mail]
        self.assertEqual([tile.undeliverable for tile in tiles], [False, True])
        self.assertContains(response, "cd-chat__mail--failed")
        self.assertContains(response, "removed after a year")

    def test_older_tiles_come_with_earlier_messages(self):
        chat = self.family_chat()
        old = self.mail(subject="Old booking")
        EmailMessage.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
        for number in range(55):
            services.write(chat, self.parent, f"Message {number}", side=Side.FAMILY)
        self.client.force_login(self.parent)
        first = self.client.get(reverse("chat_conversation", args=[chat.pk]))
        self.assertFalse(any(item.is_mail for item in first.context["bubbles"]))
        older = self.client.get(
            reverse("chat_conversation", args=[chat.pk]) + f"?before={first.context['oldest_id']}",
            headers={"HX-Request": "true"},
        )
        self.assertContains(older, "Old booking")


REPLY_SETTINGS = {
    "MESSAGES_REPLY_ADDRESS": "reply+{token}@replies.example.org",
    "MESSAGES_REPLY_IMAP_HOST": "imap.example.org",
    "MESSAGES_REPLY_REQUIRE_AUTHENTICATION": True,
    "MESSAGES_REPLY_AUTHSERV_ID": "mx.example.org",
}
PASSED = "mx.example.org; spf=pass smtp.mailfrom=example.com; dkim=pass header.d=example.com; dmarc=pass"


class QuoteCuttingTests(TestCase):
    """Phase 5b: only the new text of a reply by email (conversations.quotes)."""

    def cut(self, text):
        from .quotes import new_text

        return new_text(text)

    def test_the_common_quote_marks(self):
        cases = [
            "Thanks, see you!\n\nOn Sat, 5 Dec 2026 at 10:00, CoderDojo <noreply@x> wrote:\n> Hi",
            "Thanks, see you!\n\nOp za 5 dec. 2026 om 10:00 schreef CoderDojo <noreply@x>:\n> Hallo",
            "Thanks, see you!\n\nLe sam. 5 déc. 2026 à 10:00, CoderDojo <noreply@x> a écrit :\n> Bonjour",
            "Thanks, see you!\n\nOn Sat, 5 Dec 2026 at 10:00, CoderDojo Belgium\n<noreply@x> wrote:\n\nHi",
            "Thanks, see you!\n\n-----Original Message-----\nFrom: CoderDojo\nHi",
            "Thanks, see you!\n\n-----Oorspronkelijk bericht-----\nVan: CoderDojo",
            "Thanks, see you!\n________________________________\nFrom: CoderDojo\nSent: Saturday",
            "Thanks, see you!\n\nVan: CoderDojo <noreply@x>\nVerzonden: zaterdag 5 december 2026\nAan: Ann",
            "Thanks, see you!\n\nDe : CoderDojo <noreply@x>\nEnvoyé : samedi 5 décembre 2026\nÀ : Ann",
            "Thanks, see you!\n-- \nAnn Peeters\n0470 00 00 00",
            "Thanks, see you!\n\nSent from my iPhone",
            "Thanks, see you!\n\nVerstuurd vanaf mijn iPhone",
        ]
        for text in cases:
            self.assertEqual(self.cut(text), "Thanks, see you!", text)

    def test_ordinary_lines_stay(self):
        text = "On Saturday Emma can't come.\nFrom: home, by bike.\nLe vendredi alors?"
        self.assertEqual(self.cut(text), text)

    def test_html_only_reply(self):
        from .quotes import html_to_text, new_text

        markup = (
            "<html><head><style>p{}</style></head><body><div>Thanks,<br>see you!</div>"
            '<div class="gmail_quote"><div>On Sat … wrote:</div><blockquote>Hi</blockquote></div></body></html>'
        )
        self.assertEqual(new_text(html_to_text(markup)), "Thanks,\nsee you!")


class ReplyTokenTests(TestCase):
    @override_settings(**REPLY_SETTINGS)
    def test_round_trip_any_case_and_a_changed_token(self):
        from . import reply_tokens

        address = reply_tokens.address(reply_tokens.DOJO, 12345, 678)
        self.assertTrue(address.startswith("reply+d"))
        self.assertLessEqual(len(address.split("@")[0]), 64)
        target = reply_tokens.token_in(address.upper())
        self.assertEqual((target.kind, target.target_id, target.user_id), ("d", 12345, 678))
        token = address.split("+")[1].split("@")[0]
        forged = token.replace("d9ix", "d9iy", 1)
        self.assertIsNone(reply_tokens.read_token(forged))
        self.assertIsNone(reply_tokens.read_token("c1-2-0123456789abcdef"))

    def test_off_without_an_address(self):
        from . import reply_tokens

        with override_settings(MESSAGES_REPLY_ADDRESS=""):
            self.assertEqual(reply_tokens.address(reply_tokens.DOJO, 1, 2), "")


class _FakeReplyMailbox:
    """Stands in for the replies mailbox: `messages` maps uid -> a mail."""

    messages = {}

    def __init__(self, config=None):
        self.key = config.key("fake") if config else "fake"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def unprocessed_uids(self):
        from mailing.models import ProcessedImapMessage

        seen = set(ProcessedImapMessage.objects.filter(mailbox=self.key).values_list("uid", flat=True))
        return [uid for uid in self.messages if str(uid) not in seen]

    def fetch(self, uid):
        return self.messages[uid]


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS, **REPLY_SETTINGS)
class ReplyByEmailTests(ChatTestMixin, TestCase):
    """Phase 5b: answering a chat's mail, or a tile mail, by email."""

    def setUp(self):
        super().setUp()
        call_command("load_mail_templates", stdout=StringIO())
        self.later = timezone.now() + timedelta(minutes=11)

    def process(self, *mails):
        from .replies import ReplyProcessor

        start = max(_FakeReplyMailbox.messages, default=0) + 1
        _FakeReplyMailbox.messages = {start + i: mail for i, mail in enumerate(mails)}
        return ReplyProcessor(mailbox_class=_FakeReplyMailbox).process()

    def reply(self, user, to, text="Yes, Emma comes!", **kwargs):
        from .testing import reply_mail

        kwargs.setdefault("authentication", PASSED)
        kwargs.setdefault("quote", "On Sat, CoderDojo <noreply@x> wrote:\n> Will Emma come?")
        return reply_mail(user.email, to, text, **kwargs)

    def chat_mail(self):
        chat = self.family_chat()
        services.write(chat, self.mentor, "Will Emma come?", side=Side.TEAM)
        announce.announce_due(now=self.later)
        mail = EmailMessage.objects.get(user=self.parent, template_key="chat_messages")
        EmailMessage.objects.filter(pk=mail.pk).update(message_id="<chat-1@coolregistration.localhost>")
        mail.refresh_from_db()
        return chat, mail

    def test_a_chat_mail_has_its_reply_address_and_says_so(self):
        _chat, mail = self.chat_mail()
        self.assertTrue(mail.reply_to.startswith("reply+d"))
        self.assertIn("You can also answer this mail", mail.body)
        with override_settings(MESSAGES_REPLY_ADDRESS=""):
            services.write(self.family_chat(), self.mentor, "Again", side=Side.TEAM)
            announce.announce_due(now=self.later + timedelta(minutes=11))
        off = EmailMessage.objects.filter(user=self.parent, template_key="chat_messages").latest("pk")
        self.assertEqual(off.reply_to, "")
        self.assertNotIn("You can also answer this mail", off.body)

    def test_a_team_member_gets_the_chats_own_address(self):
        chat = self.family_chat()
        services.write(chat, self.parent, "Can Emma come?", side=Side.FAMILY)
        announce.announce_due(now=self.later)
        mail = EmailMessage.objects.get(user=self.mentor, template_key="chat_messages")
        from .reply_tokens import token_in

        target = token_in(mail.reply_to)
        self.assertEqual((target.kind, target.target_id, target.user_id), ("c", chat.pk, self.mentor.pk))

    def test_a_tile_mail_replaces_the_dojos_address_never_for_account_mail(self):
        from mailing.services import send

        booking = send(self.parent, MailCategory.REGISTRATION, "registration_confirmed", {}, dojo=self.dojo)
        self.assertTrue(booking.reply_to.startswith("reply+d"))
        news = send(self.parent, MailCategory.DOJO_NEWS, "registration_confirmed", {}, dojo=self.dojo, reply_to="d@x")
        self.assertTrue(news.reply_to.startswith("reply+d"))
        account = send(self.parent, MailCategory.SERVICE, "registration_confirmed", {}, dojo=self.dojo, reply_to="d@x")
        self.assertEqual(account.reply_to, "d@x")
        with override_settings(MESSAGES_REPLY_ADDRESS=""):
            self.assertEqual(
                send(self.parent, MailCategory.REGISTRATION, "registration_confirmed", {}, dojo=self.dojo).reply_to,
                "",
            )

    def test_a_reply_lands_in_the_chat_without_its_quote(self):
        chat, mail = self.chat_mail()
        posted = self.process(self.reply(self.parent, mail.reply_to, in_reply_to=mail.message_id, attachments=2))
        self.assertEqual(posted, 1)
        from monitoring import recorder

        self.assertEqual(recorder.events()["chat_reply"], {"posted": 1})
        message = chat.messages.latest("pk")
        self.assertEqual(
            (message.body, message.side, message.author, message.by_email, message.in_reply_to_mail),
            ("Yes, Emma comes!", Side.FAMILY, self.parent, True, mail),
        )
        self.assertEqual(message.attachments_dropped, 2)
        self.assertTrue(Delivery.objects.filter(message=message, user=self.mentor).exists())
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[chat.pk]))
        self.assertContains(response, f"By email, in reply to: {mail.subject}")
        self.assertContains(response, "2 attachments weren")
        # Never twice.
        from .replies import ReplyProcessor

        self.assertEqual(ReplyProcessor(mailbox_class=_FakeReplyMailbox).process(), 0)
        self.assertEqual(chat.messages.filter(by_email=True).count(), 1)

    def test_what_isnt_posted(self):
        chat, mail = self.chat_mail()
        other = User.objects.create_user(username="other", email="other@example.com")
        refused = [
            self.reply(other, mail.reply_to),  # someone else
            self.reply(self.parent, mail.reply_to, authentication=""),  # not authenticated
            # A header the sender wrote itself, under our server's own one.
            self.reply(self.parent, mail.reply_to, authentication="mx.example.org; dmarc=fail"),
            self.reply(self.parent, mail.reply_to, headers={"Auto-Submitted": "auto-replied"}),  # out of office
            self.reply(self.parent, mail.reply_to.replace("reply+d", "reply+c")),  # a changed token
            self.reply(self.parent, "dojo@example.org"),  # no reply address
            self.reply(self.parent, mail.reply_to, text=""),  # only the quote
        ]
        refused[2]["Authentication-Results"] = "evil.example.net; dmarc=pass"
        before = chat.messages.count()
        self.assertEqual(self.process(*refused), 0)
        self.assertEqual(chat.messages.count(), before)
        from monitoring import recorder

        self.assertEqual(
            recorder.events()["chat_reply"],
            {
                "wrong_sender": 1,
                "not_authenticated": 2,
                "auto_reply": 1,
                "no_reply_address": 2,
                "empty": 1,
            },
        )

    def test_spf_and_dkim_without_dmarc_and_the_devcontainer_switch(self):
        chat, mail = self.chat_mail()
        spf_dkim = "mx.example.org; spf=pass smtp.mailfrom=example.com; dkim=pass header.d=example.com"
        self.assertEqual(self.process(self.reply(self.parent, mail.reply_to, authentication=spf_dkim)), 1)
        with override_settings(MESSAGES_REPLY_REQUIRE_AUTHENTICATION=False):
            self.assertEqual(self.process(self.reply(self.parent, mail.reply_to, authentication="")), 1)
        self.assertEqual(chat.messages.filter(by_email=True).count(), 2)

    def test_a_team_member_answers_unless_their_role_asks_for_two_step_login(self):
        from accounts import sign_in
        from accounts.models import SignInRequirement

        self.addCleanup(sign_in.clear_policy_cache)
        chat = self.family_chat()
        services.write(chat, self.parent, "Can Emma come?", side=Side.FAMILY)
        announce.announce_due(now=self.later)
        mail = EmailMessage.objects.get(user=self.mentor, template_key="chat_messages")
        self.assertEqual(self.process(self.reply(self.mentor, mail.reply_to, text="Sure!")), 1)
        self.assertEqual(chat.messages.latest("pk").side, Side.TEAM)
        SignInRequirement.objects.create(role=SignInRequirement.MENTOR, level=SignInRequirement.TWO_STEP)
        self.assertEqual(self.process(self.reply(self.mentor, mail.reply_to, text="Again")), 0)

    def test_an_answer_to_a_group_goes_to_the_familys_own_chat(self):
        group = services.create_group(self.dojo, self.champion, "Scratch", [self.ninja])
        services.write(group, self.champion, "Bring a laptop", side=Side.TEAM)
        announce.announce_due(now=self.later)
        mail = EmailMessage.objects.get(user=self.parent, template_key="chat_group_messages")
        self.assertIn("Or answer this mail", mail.body)
        self.assertEqual(self.process(self.reply(self.parent, mail.reply_to, text="OK")), 1)
        self.assertFalse(group.messages.filter(by_email=True).exists())
        own = Conversation.objects.get(dojo=self.dojo, family=self.parent, kind=Conversation.DOJO_CHAT)
        self.assertEqual(own.messages.get(by_email=True).body, "OK")

    def test_its_own_log_of_handled_mail_beside_the_bounce_readers(self):
        from mailing.bounce import bounce_mailbox

        from .replies import reply_mailbox

        self.assertEqual(bounce_mailbox().key("pop3:mailpit"), "pop3:mailpit")
        self.assertEqual(reply_mailbox().key("pop3:mailpit"), "replies:pop3:mailpit")

    def test_off_without_a_mailbox(self):
        from .tasks import process_replies

        with override_settings(MESSAGES_REPLY_IMAP_HOST=""):
            self.assertEqual(process_replies(), 0)


DEV_VAPID = "Bb1rkiClNAI3PDhlPFfSGuXwdb8yzPsWiHHmPJIUiN4"


def _b64(value):
    import base64

    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


class _Device:
    """A browser's side of Web Push: its key pair and auth secret."""

    def __init__(self, endpoint="https://fcm.googleapis.com/fcm/send/abc"):
        import os

        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        self.endpoint = endpoint
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth_secret = os.urandom(16)
        self.p256dh = _b64(
            self.key.public_key().public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
            )
        )
        self.auth = _b64(self.auth_secret)

    def json(self):
        return {"endpoint": self.endpoint, "keys": {"p256dh": self.p256dh, "auth": self.auth}}

    def read(self, body):
        import json

        import http_ece

        return json.loads(http_ece.decrypt(body, private_key=self.key, auth_secret=self.auth_secret))


class _Response:
    def __init__(self, status_code=201):
        self.status_code = status_code


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS, WEB_PUSH_VAPID_PRIVATE_KEY=DEV_VAPID)
class PushTests(ChatTestMixin, TestCase):
    """Phase 6: the chat as an app, and push on phones (conversations.push, conversations.pwa)."""

    def setUp(self):
        super().setUp()
        call_command("load_mail_templates", stdout=StringIO())
        self.device = _Device()
        self.later = timezone.now() + timedelta(minutes=11)

    def subscribe(self, user, device=None):
        self.client.force_login(user)
        return self.client.post(
            reverse("chat_push_subscribe"),
            data=json.dumps((device or self.device).json()),
            content_type="application/json",
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) Gecko/20100101 Firefox/133.0"},
        )

    def write_and_push(self, status_code=201, text="Doors open at 13:30", author=None):
        sent = []

        def post(url, data, headers, timeout, allow_redirects=True):
            self.assertFalse(allow_redirects)
            sent.append((url, data, headers))
            return _Response(status_code)

        from . import tasks

        with (
            patch("conversations.push.requests.post", side_effect=post),
            patch.object(tasks.push_new_message, "delay", side_effect=tasks.push_new_message),
            self.captureOnCommitCallbacks(execute=True),
        ):
            message = services.write(self.family_chat(), author or self.mentor, text, side=Side.TEAM)
        return message, sent

    def test_turning_notifications_on_and_off(self):
        from .models import PushSubscription

        self.assertEqual(self.subscribe(self.parent).status_code, 200)
        device = PushSubscription.objects.get(user=self.parent)
        self.assertEqual((device.endpoint, device.device_label), (self.device.endpoint, "Firefox on Android"))
        # The same browser again, or after a login as someone else: one row, now theirs.
        self.subscribe(self.mentor)
        self.assertEqual(PushSubscription.objects.get().user, self.mentor)
        bad = _Device("http://fcm.googleapis.com/x")
        self.assertEqual(self.subscribe(self.parent, bad).status_code, 400)
        broken = _Device("https://fcm.googleapis.com/y")
        broken.auth = "abc"
        self.assertEqual(self.subscribe(self.parent, broken).status_code, 400)
        self.client.force_login(self.mentor)
        self.client.post(
            reverse("chat_push_unsubscribe"),
            data=json.dumps({"endpoint": self.device.endpoint}),
            content_type="application/json",
        )
        self.assertFalse(PushSubscription.objects.exists())

    def test_the_settings_page_lists_devices_and_removes_only_ones_own(self):
        from .models import PushSubscription

        self.subscribe(self.parent)
        device = PushSubscription.objects.get()
        response = self.client.get(reverse("chat_settings"))
        self.assertContains(response, "Firefox on Android")
        self.assertContains(response, 'data-push-key="B')
        self.client.force_login(self.mentor)
        self.assertEqual(self.client.post(reverse("chat_push_remove", args=[device.pk])).status_code, 404)
        self.client.force_login(self.parent)
        self.client.post(reverse("chat_push_remove", args=[device.pk]))
        self.assertFalse(PushSubscription.objects.exists())
        with override_settings(WEB_PUSH_VAPID_PRIVATE_KEY=""):
            self.assertNotContains(self.client.get(reverse("chat_settings")), "data-push-key")

    def test_a_message_is_pushed_encrypted_and_signed_then_no_mail(self):
        self.subscribe(self.parent)
        message, sent = self.write_and_push()
        self.assertEqual(len(sent), 1)
        url, body, headers = sent[0]
        self.assertEqual(url, self.device.endpoint)
        self.assertEqual(
            self.device.read(body),
            {
                "title": "Ghent",
                "body": "Bram: Doors open at 13:30",
                "url": f"/chat/{message.conversation_id}/",
                "tag": f"chat-{message.conversation_id}",
            },
        )
        self.assertTrue(headers["Authorization"].startswith("vapid t="))
        self.assertEqual(headers["Content-Encoding"], "aes128gcm")
        delivery = Delivery.objects.get(message=message, user=self.parent)
        self.assertIsNotNone(delivery.pushed_at)
        from monitoring import recorder

        self.assertEqual(recorder.events()["chat_push"], {"sent": 1})
        from .metrics import figures

        self.assertEqual(figures(), {"push_devices": 1, "deliveries_pending": 1})
        announce.announce_due(now=self.later)
        self.assertFalse(EmailMessage.objects.filter(user=self.parent).exists())
        delivery.refresh_from_db()
        self.assertEqual(delivery.outcome, Delivery.PUSHED)
        self.client.force_login(self.mentor)
        self.assertContains(self.client.get(reverse("chat_conversation", args=[message.conversation_id])), "Pushed at")

    def test_only_addresses_on_a_known_push_service_are_taken(self):
        from .models import PushSubscription
        from .push import is_push_service

        for endpoint in (
            "https://fcm.googleapis.com/fcm/send/abc",
            "https://updates.push.services.mozilla.com/wpush/v2/abc",
            "https://web.push.apple.com/QGx",
            "https://wns2-db5p.notify.windows.com/w/?token=abc",
            "https://FCM.googleapis.com./fcm/send/abc",
            "https://fcm.googleapis.com:443/fcm/send/abc",
        ):
            self.assertTrue(is_push_service(endpoint), endpoint)
        for endpoint in (
            "http://fcm.googleapis.com/fcm/send/abc",
            "https://127.0.0.1/x",
            "https://localhost/x",
            "https://169.254.169.254/latest/meta-data/",
            "https://db:3306/x",
            "https://fcm.googleapis.com:8443/x",
            "https://fcm.googleapis.com.evil.example/x",
            "https://evilfcm.googleapis.com/x",
            "https://push.apple.com.evil.example/x",
            "https://user:pw@fcm.googleapis.com/x",
            "https://evil.example\\@fcm.googleapis.com/x",
            "https://[::1]/x",
            "https://fcm.googleapis.com:99999/x",
            "",
        ):
            self.assertFalse(is_push_service(endpoint), endpoint)
        self.assertEqual(self.subscribe(self.parent, _Device("https://10.0.0.5/internal")).status_code, 400)
        self.assertFalse(PushSubscription.objects.exists())

    def test_a_saved_address_off_the_push_services_is_never_posted_to(self):
        from .models import PushSubscription

        self.subscribe(self.parent)
        # A row saved before the check (or edited in the admin) points elsewhere.
        PushSubscription.objects.update(endpoint="https://169.254.169.254/latest/meta-data/")
        _message, sent = self.write_and_push()
        self.assertEqual(sent, [])
        self.assertFalse(PushSubscription.objects.exists())
        from monitoring import recorder

        self.assertEqual(recorder.events()["chat_push"], {"not_push_service": 1})

    def test_a_redirect_is_not_followed(self):
        from .models import PushSubscription

        self.subscribe(self.parent)
        _message, sent = self.write_and_push(status_code=307)
        self.assertEqual(len(sent), 1)
        self.assertEqual(PushSubscription.objects.get().failures, 1)

    def test_the_vapid_token_names_the_push_service_and_us(self):
        import base64

        self.subscribe(self.parent)
        _message, sent = self.write_and_push()
        token = sent[0][2]["Authorization"].split("t=", 1)[1].split(",", 1)[0]
        claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
        self.assertEqual(claims["aud"], "https://fcm.googleapis.com")
        self.assertTrue(claims["sub"].startswith("mailto:"))

    def test_a_gone_device_is_forgotten_and_a_failing_one_after_the_limit(self):
        from .models import PushSubscription

        self.subscribe(self.parent)
        message, _sent = self.write_and_push(status_code=410)
        self.assertFalse(PushSubscription.objects.exists())
        from monitoring import recorder

        self.assertEqual(recorder.events()["chat_push"], {"gone": 1})
        self.assertIsNone(Delivery.objects.get(message=message, user=self.parent).pushed_at)
        self.subscribe(self.parent)
        PushSubscription.objects.update(failures=PushSubscription.FAILURE_LIMIT - 1)
        self.write_and_push(status_code=500)
        self.assertFalse(PushSubscription.objects.exists())

    def test_a_muted_chat_isnt_pushed(self):
        self.subscribe(self.parent)
        chat = self.family_chat()
        services.mute(chat, self.parent, Side.FAMILY, "always")
        _message, sent = self.write_and_push()
        self.assertEqual(sent, [])

    def test_nothing_queued_without_a_device_or_a_key(self):
        from . import tasks

        with patch.object(tasks.push_new_message, "delay") as delay, self.captureOnCommitCallbacks(execute=True):
            services.write(self.family_chat(), self.mentor, "Hi", side=Side.TEAM)
        delay.assert_not_called()
        self.subscribe(self.parent)
        with (
            override_settings(WEB_PUSH_VAPID_PRIVATE_KEY=""),
            patch.object(tasks.push_new_message, "delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            services.write(self.family_chat(), self.mentor, "Hi", side=Side.TEAM)
        delay.assert_not_called()

    def test_the_app_manifest_and_service_worker(self):
        worker = self.client.get("/sw.js")
        self.assertEqual(worker["Content-Type"], "text/javascript")
        self.assertIn("showNotification", worker.content.decode())
        manifest = self.client.get("/manifest.webmanifest").json()
        self.assertEqual((manifest["start_url"], manifest["display"]), ("/chat/", "standalone"))
        self.client.force_login(self.parent)
        self.assertContains(self.client.get(reverse("chat_home")), 'rel="manifest"')

    def test_device_labels(self):
        cases = {
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1": "Safari on iPhone",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0": "Edge on Windows",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36": "Chrome on macOS",
            "": "A browser",
        }
        for agent, label in cases.items():
            self.assertEqual(services.device_label(agent), label)


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class ChatConsumerTests(TransactionTestCase):
    """conversations.consumers.ChatConsumer, tested like the admin side's
    bell (dojos.tests.NotificationConsumerTests): InMemoryChannelLayer
    instead of Redis, and TransactionTestCase, since the consumer's database
    access runs on another thread with its own connection."""

    def setUp(self):
        cache.clear()
        self.champion = make_champion(username="champ")
        self.dojo = make_dojo("Ghent", champion=self.champion)
        self.parent, self.ninja = make_family(dojo=self.dojo)
        self.chat = services.open_as_family(self.parent, self.dojo)

    def communicator(self, user, conversation_id=None):
        from .consumers import ChatConsumer

        path = f"/ws/chat/{conversation_id}/" if conversation_id else "/ws/chat/"
        communicator = WebsocketCommunicator(ChatConsumer.as_asgi(), path)
        communicator.scope["url_route"] = {"kwargs": {"conversation_id": conversation_id} if conversation_id else {}}
        communicator.scope["user"] = user
        return communicator

    async def test_the_family_and_the_team_are_accepted(self):
        for user in (self.parent, self.champion):
            communicator = self.communicator(user, self.chat.pk)
            connected, _ = await communicator.connect()
            self.assertTrue(connected, user)
            await communicator.disconnect()

    async def test_someone_who_cant_read_the_chat_is_refused(self):
        stranger, _child = await sync_to_async(make_family)("stranger")
        other_champion = await sync_to_async(make_champion)(username="other")
        for user in (stranger, other_champion):
            connected, _ = await self.communicator(user, self.chat.pk).connect()
            self.assertFalse(connected, user)

    async def test_a_childs_login_is_refused(self):
        kid = await sync_to_async(User.objects.create_user)(username="kid", password="pw", account_type=User.NINJA)
        connected, _ = await self.communicator(kid).connect()
        self.assertFalse(connected)

    async def test_a_new_message_is_pushed_to_the_open_chat(self):
        communicator = self.communicator(self.parent, self.chat.pk)
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        await sync_to_async(services.write)(self.chat, self.champion, "Doors open at 13:30", side=Side.TEAM)
        html = await communicator.receive_from(timeout=5)
        self.assertIn("Doors open at 13:30", html)
        self.assertIn('hx-swap-oob="beforeend:#chat-log"', html)
        self.assertIn(f'id="chat-row-{self.chat.pk}"', html)
        await communicator.disconnect()

    async def test_the_list_without_an_open_chat_gets_only_the_row(self):
        communicator = self.communicator(self.parent)
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        await sync_to_async(services.write)(self.chat, self.champion, "Hello", side=Side.TEAM)
        html = await communicator.receive_from(timeout=5)
        self.assertIn(f'id="chat-row-{self.chat.pk}"', html)
        self.assertNotIn("#chat-log", html)
        await communicator.disconnect()

    async def test_access_is_checked_again_for_every_change(self):
        mentor = await sync_to_async(make_mentor)(username="mentor")
        membership = await sync_to_async(add_member)(self.dojo, mentor)
        communicator = self.communicator(mentor, self.chat.pk)
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        # Left the team while the page was open: nothing more is pushed.
        await sync_to_async(membership.delete)()
        await communicator.send_input(
            {"type": "chat.change", "conversation": self.chat.pk, "message": 0, "new": False}
        )
        self.assertTrue(await communicator.receive_nothing(timeout=0.5))
        await communicator.disconnect()

    async def test_typing_is_shown_to_the_others(self):
        listener = self.communicator(self.champion, self.chat.pk)
        typer = self.communicator(self.parent, self.chat.pk)
        self.assertTrue((await listener.connect())[0])
        self.assertTrue((await typer.connect())[0])
        await typer.send_to(text_data='{"typing": 1}')
        html = await listener.receive_from(timeout=5)
        self.assertIn("is typing", html)
        self.assertIn('id="chat-typing"', html)
        self.assertTrue(await typer.receive_nothing(timeout=0.3))
        await listener.disconnect()
        await typer.disconnect()

    async def test_a_thread_reply_goes_to_the_thread_and_updates_the_chat(self):
        team = await sync_to_async(services.team_channel)(self.dojo)
        mentor = await sync_to_async(make_mentor)(username="mentor2")
        await sync_to_async(add_member)(self.dojo, mentor)
        await sync_to_async(services.sync_members)(team)
        root = await sync_to_async(services.write)(team, mentor, "Root", side=Side.TEAM)
        in_thread = self.communicator(self.champion, team.pk)
        in_thread.scope["url_route"] = {"kwargs": {"conversation_id": team.pk, "thread_id": root.pk}}
        in_chat = self.communicator(self.champion, team.pk)
        self.assertTrue((await in_thread.connect())[0])
        self.assertTrue((await in_chat.connect())[0])
        await sync_to_async(services.write)(team, mentor, "In the thread", side=Side.TEAM, thread_root=root)
        thread_html = await in_thread.receive_from(timeout=5)
        chat_html = await in_chat.receive_from(timeout=5)
        self.assertIn("In the thread", thread_html)
        self.assertIn("1 reply", chat_html)
        # The chat shows the first message's new count, not the reply itself.
        self.assertNotIn("beforeend:#chat-log", chat_html)
        self.assertNotIn('<p class="cd-chat__text body">In the thread</p>', chat_html)
        await in_thread.disconnect()
        await in_chat.disconnect()


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS)
class ChatInAdminAreaTests(ChatTestMixin, TestCase):
    """A dojo's team reads its chats in the dojo's admin area
    (conversations.views.common._shell); a family, and the team's own family chats,
    in the public site's shell."""

    ADMIN = "conversations/_admin_base.html"
    PUBLIC = "conversations/_public_base.html"

    def test_the_sidebar_opens_the_dojos_chats_in_its_admin_area(self):
        services.write(self.family_chat(), self.parent, "Hello", side=Side.FAMILY)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_dojo", args=[self.dojo.pk]))
        self.assertTemplateUsed(response, self.ADMIN)
        self.assertTemplateUsed(response, "dojos/_admin_base.html")
        self.assertEqual(response.context["active"], "chats")
        self.assertContains(response, reverse("chat_dojo", args=[self.dojo.pk]))
        self.assertEqual(len(response.context["rows"]["team"]), 1)
        dashboard = self.client.get(reverse("dojo_dashboard", kwargs={"dojo_id": self.dojo.pk}))
        self.assertContains(dashboard, reverse("chat_dojo", args=[self.dojo.pk]))

    def test_only_that_dojos_team_chats_are_listed(self):
        other = make_dojo("Antwerp", champion=make_champion(username="other_champ"))
        add_member(other, self.mentor)
        other_parent, _ninja = make_family("other", dojo=other)
        services.write(services.open_as_family(other_parent, other), other_parent, "Hi", side=Side.FAMILY)
        services.write(self.family_chat(), self.parent, "Hello", side=Side.FAMILY)
        # The mentor's own chat as a parent stays out of the admin area.
        _kid = Ninja.objects.create(name="Lou", family_name="Peeters", home_dojo=self.dojo)
        Guardianship.objects.create(guardian=self.mentor, ninja=_kid)
        services.write(services.open_as_family(self.mentor, self.dojo), self.mentor, "As a parent", side=Side.FAMILY)
        self.client.force_login(self.mentor)
        rows = self.client.get(reverse("chat_dojo", args=[self.dojo.pk])).context["rows"]
        listed = [row for section in rows.values() for row in section]
        self.assertTrue(listed)
        self.assertTrue(all(row.conversation.dojo_id == self.dojo.pk for row in listed))
        self.assertTrue(all(row.side == Side.TEAM for row in listed))
        everything = self.client.get(reverse("chat_home")).context["rows"]
        self.assertEqual(len(everything["team"]), 2)
        self.assertEqual(len(everything["family"]), 1)

    def test_the_dojos_chats_need_a_place_on_its_team(self):
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(reverse("chat_dojo", args=[self.dojo.pk])).status_code, 404)
        self.mentor.background_check_expires_at = timezone.now() - timedelta(days=1)
        self.mentor.save()
        self.client.force_login(self.mentor)
        self.assertEqual(self.client.get(reverse("chat_dojo", args=[self.dojo.pk])).status_code, 404)

    def test_a_chat_opens_in_the_shell_of_the_side_reading_it(self):
        chat = self.family_chat()
        url = reverse("chat_conversation", args=[chat.pk])
        self.client.force_login(self.champion)
        self.assertTemplateUsed(self.client.get(url), self.ADMIN)
        self.assertTemplateUsed(self.client.get(reverse("chat_info", args=[chat.pk])), self.ADMIN)
        self.assertTemplateUsed(self.client.get(reverse("chat_new", args=[self.dojo.pk])), self.ADMIN)
        self.client.force_login(self.parent)
        response = self.client.get(url)
        self.assertTemplateUsed(response, self.PUBLIC)
        self.assertTemplateNotUsed(response, "dojos/_admin_base.html")
        self.assertTemplateUsed(self.client.get(reverse("chat_home")), self.PUBLIC)

    def test_a_team_channel_opens_in_the_admin_area(self):
        channel = services.team_channel(self.dojo)
        self.client.force_login(self.mentor)
        response = self.client.get(reverse("chat_conversation", args=[channel.pk]))
        self.assertTemplateUsed(response, self.ADMIN)
        self.assertContains(response, reverse("chat_dojo", args=[self.dojo.pk]))


@override_settings(CHANNEL_LAYERS=IN_MEMORY_CHANNEL_LAYERS, **REPLY_SETTINGS)
class VisitorChatTests(ChatTestMixin, TestCase):
    """Someone without an account writes to a dojo from its page
    (conversations.visitors, DATA_MODEL_MESSAGES.md §32 decision 21)."""

    def setUp(self):
        super().setUp()
        call_command("load_mail_templates", stdout=StringIO())
        self.later = timezone.now() + timedelta(minutes=11)

    def write(self, email="an@example.com", message="Is there room for a 9-year-old?", **extra):
        data = {"name": "An  Janssens", "email": email, "message": message, **extra}
        return self.client.post(reverse("chat_visitor_write", args=[self.dojo.pk]), data, REMOTE_ADDR="10.0.0.1")

    def confirm_link(self, email="an@example.com"):
        mail = EmailMessage.objects.filter(recipient=email, template_key="chat_visitor_confirm").latest("pk")
        return mail.body.split("/chat/visitor/confirm/")[1].split("/")[0]

    def send_confirmed(self, email="an@example.com", message="Is there room for a 9-year-old?"):
        self.write(email, message)
        token = self.confirm_link(email)
        self.client.post(reverse("chat_visitor_confirm", args=[token]))
        return Conversation.objects.get(dojo=self.dojo, kind=Conversation.VISITOR_CHAT, visitor_email=email)

    def test_the_dojo_page_offers_the_form_when_logged_out_and_the_chat_when_logged_in(self):
        page = self.client.get(reverse("dojo_detail", args=[self.dojo.pk]))
        self.assertContains(page, reverse("chat_visitor_write", args=[self.dojo.pk]))
        self.client.force_login(self.parent)
        self.assertRedirects(
            self.client.get(reverse("chat_visitor_write", args=[self.dojo.pk])),
            reverse("chat_with_dojo", args=[self.dojo.pk]),
            fetch_redirect_response=False,
        )

    def test_a_dojo_that_isnt_public_has_no_form(self):
        draft = make_dojo("Draft", champion=make_champion(username="c2", email="c2@example.com"), status=Dojo.DRAFT)
        self.assertEqual(self.client.get(reverse("chat_visitor_write", args=[draft.pk])).status_code, 404)

    def test_the_form_only_mails_a_confirmation_link(self):
        response = self.write(email="AN@Example.com")
        self.assertRedirects(response, reverse("chat_visitor_write", args=[self.dojo.pk]) + "?sent=1")
        request = VisitorRequest.objects.get()
        self.assertEqual((request.email, request.name), ("an@example.com", "An Janssens"))
        mail = EmailMessage.objects.get(template_key="chat_visitor_confirm")
        self.assertEqual((mail.recipient, mail.user), ("an@example.com", None))
        self.assertIn("Is there room for a 9-year-old?", mail.body)
        self.assertFalse(Conversation.objects.filter(kind=Conversation.VISITOR_CHAT).exists())
        self.assertFalse(Notification.objects.exists())
        self.assertContains(self.client.get(response.url), "Check your mailbox")

    def test_a_robot_filling_the_hidden_field_gets_the_same_page_and_nothing_happens(self):
        response = self.write(website="http://spam.example")
        self.assertRedirects(response, reverse("chat_visitor_write", args=[self.dojo.pk]) + "?sent=1")
        self.assertFalse(VisitorRequest.objects.exists())
        self.assertFalse(EmailMessage.objects.exists())

    def test_opening_the_link_sends_nothing_the_button_does(self):
        self.write()
        token = self.confirm_link()
        page = self.client.get(reverse("chat_visitor_confirm", args=[token]))
        self.assertContains(page, "Send the message")
        self.assertFalse(Conversation.objects.filter(kind=Conversation.VISITOR_CHAT).exists())
        done = self.client.post(reverse("chat_visitor_confirm", args=[token]))
        self.assertContains(done, "Your message was sent")
        chat = Conversation.objects.get(kind=Conversation.VISITOR_CHAT)
        self.assertEqual(
            (chat.visitor_name, chat.visitor_email, chat.needs_answer), ("An Janssens", "an@example.com", True)
        )
        message = chat.messages.get()
        self.assertEqual((message.author, message.author_name, message.side), (None, "An Janssens", Side.FAMILY))
        self.assertFalse(VisitorRequest.objects.exists())
        self.assertEqual(set(Notification.objects.values_list("recipient__username", flat=True)), {"champ", "mentor"})
        self.assertEqual(set(Delivery.objects.values_list("user__username", flat=True)), {"champ", "mentor"})
        again = self.client.post(reverse("chat_visitor_confirm", args=[token]))
        self.assertEqual(again.status_code, 400)
        self.assertEqual(chat.messages.count(), 1)

    def test_an_expired_link_does_nothing(self):
        self.write()
        token = self.confirm_link()
        VisitorRequest.objects.update(created_at=timezone.now() - timedelta(hours=49))
        self.assertEqual(self.client.get(reverse("chat_visitor_confirm", args=[token])).status_code, 404)
        self.assertEqual(self.client.post(reverse("chat_visitor_confirm", args=[token])).status_code, 400)
        self.assertFalse(Conversation.objects.filter(kind=Conversation.VISITOR_CHAT).exists())
        from privacy.retention import remove_visitor_requests

        self.assertEqual(remove_visitor_requests(), 1)

    def test_writing_again_lands_in_the_same_chat(self):
        chat = self.send_confirmed()
        self.send_confirmed(message="And for her brother?")
        self.assertEqual(Conversation.objects.filter(kind=Conversation.VISITOR_CHAT).count(), 1)
        self.assertEqual(chat.messages.count(), 2)

    def test_the_team_reads_it_in_its_inbox_nobody_else_does(self):
        chat = self.send_confirmed()
        self.client.force_login(self.mentor)
        inbox = self.client.get(reverse("chat_dojo", args=[self.dojo.pk]))
        self.assertContains(inbox, "An Janssens")
        page = self.client.get(reverse("chat_conversation", args=[chat.pk]))
        self.assertContains(page, "an@example.com")
        self.assertContains(page, "Block this address")
        self.client.force_login(self.parent)
        self.assertEqual(self.client.get(reverse("chat_conversation", args=[chat.pk])).status_code, 404)
        other = make_champion(username="other", email="other@example.com")
        make_dojo("Bruges", champion=other)
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("chat_conversation", args=[chat.pk])).status_code, 404)

    def test_the_teams_answer_is_mailed_to_the_visitor_who_answers_by_email(self):
        chat = self.send_confirmed()
        services.write(chat, self.mentor, "Yes! Sign up on the session's page.", side=Side.TEAM)
        chat.refresh_from_db()
        self.assertFalse(chat.needs_answer)
        delivery = Delivery.objects.get(user__isnull=True)
        announce.announce_due(now=self.later)
        mail = EmailMessage.objects.get(template_key="chat_visitor_messages")
        self.assertEqual(mail.recipient, "an@example.com")
        self.assertIn("Sign up on the session's page.", mail.body)
        self.assertIn("/chat/visitor/stop/", mail.body)
        self.assertTrue(mail.reply_to.startswith("reply+v"))
        delivery.refresh_from_db()
        self.assertEqual(delivery.outcome, Delivery.MAILED)

        from .testing import reply_mail

        self.assertEqual(
            self.process(reply_mail("someone@else.example", mail.reply_to, "Hi", authentication=PASSED)), 0
        )
        self.assertEqual(
            self.process(reply_mail("an@example.com", mail.reply_to, "Great, thanks!", authentication=PASSED)), 1
        )
        answer = chat.messages.latest("pk")
        self.assertEqual((answer.body, answer.author, answer.by_email), ("Great, thanks!", None, True))
        chat.refresh_from_db()
        self.assertTrue(chat.needs_answer)

    def process(self, *mails):
        from .replies import ReplyProcessor

        start = max(_FakeReplyMailbox.messages, default=0) + 1
        _FakeReplyMailbox.messages = {start + i: mail for i, mail in enumerate(mails)}
        return ReplyProcessor(mailbox_class=_FakeReplyMailbox).process()

    def test_the_visitor_can_stop_the_mails_until_they_write_again(self):
        chat = self.send_confirmed()
        services.write(chat, self.mentor, "Hello!", side=Side.TEAM)
        announce.announce_due(now=self.later)
        mail = EmailMessage.objects.get(template_key="chat_visitor_messages")
        token = mail.body.split("/chat/visitor/stop/")[1].split("/")[0]
        self.assertContains(self.client.get(reverse("chat_visitor_stop", args=[token])), "Stop the mails")
        self.client.post(reverse("chat_visitor_stop", args=[token]))
        chat.refresh_from_db()
        self.assertIsNotNone(chat.visitor_stopped_at)
        services.write(chat, self.mentor, "Anything else?", side=Side.TEAM)
        self.assertFalse(Delivery.objects.filter(user__isnull=True, outcome=Delivery.PENDING).exists())
        self.send_confirmed(message="One more question")
        chat.refresh_from_db()
        self.assertIsNone(chat.visitor_stopped_at)
        self.assertEqual(self.client.get(reverse("chat_visitor_stop", args=["nonsense"])).status_code, 404)

    def test_blocking_closes_the_chat_and_keeps_the_address_out(self):
        chat = self.send_confirmed()
        self.client.force_login(self.mentor)
        self.client.post(reverse("chat_visitor_block", args=[chat.pk]), {"action": "block"})
        chat.refresh_from_db()
        self.assertIsNotNone(chat.visitor_blocked_at)
        self.assertFalse(chat.needs_answer)
        with self.assertRaises(ConversationError):
            services.write(chat, self.mentor, "Hello?", side=Side.TEAM)
        self.client.logout()
        self.write(message="Spam again")
        self.assertFalse(VisitorRequest.objects.exists())
        self.assertFalse(EmailMessage.objects.filter(template_key="chat_visitor_confirm").count() > 1)
        self.assertEqual(chat.messages.count(), 1)
        self.client.force_login(self.parent)
        self.assertEqual(
            self.client.post(reverse("chat_visitor_block", args=[chat.pk]), {"action": "unblock"}).status_code, 404
        )
        self.client.force_login(self.champion)
        self.client.post(reverse("chat_visitor_block", args=[chat.pk]), {"action": "unblock"})
        chat.refresh_from_db()
        self.assertIsNone(chat.visitor_blocked_at)

    def test_too_many_forms_from_one_address_or_one_client(self):
        for _ in range(3):
            self.write(email="an@example.com")
        self.assertContains(self.write(email="an@example.com"), "Too many messages for now")
        self.assertEqual(VisitorRequest.objects.count(), 3)
        cache.clear()
        for number in range(5):
            self.write(email=f"v{number}@example.com")
        self.assertContains(self.write(email="new@example.com"), "Too many messages for now")
        # The proxy's own address counts, not one the client sent along.
        self.client.post(
            reverse("chat_visitor_write", args=[self.dojo.pk]),
            {"name": "X", "email": "x@example.com", "message": "Hi"},
            REMOTE_ADDR="10.0.0.1",
            HTTP_X_FORWARDED_FOR="1.2.3.4, 10.0.0.1",
        )
        self.assertFalse(VisitorRequest.objects.filter(email="x@example.com").exists())

    def test_a_dojo_gets_a_limited_number_of_new_visitor_chats_a_day_counted_on_confirming(self):
        from . import visitors

        with override_settings(MESSAGES_VISITOR_CHATS_PER_DAY=2):
            tokens = []
            for number in range(3):
                cache.clear()
                self.write(email=f"v{number}@example.com")
                tokens.append(self.confirm_link(f"v{number}@example.com"))
            self.assertEqual(VisitorRequest.objects.count(), 3)  # forms alone use up nothing
            visitors.confirm(tokens[0])
            visitors.confirm(tokens[1])
            with self.assertRaises(visitors.VisitorError):
                visitors.confirm(tokens[2])
            self.assertTrue(VisitorRequest.objects.filter(email="v2@example.com").exists())

    def test_retention_removes_an_empty_visitor_chat(self):
        from privacy.retention import remove_old_messages

        chat = self.send_confirmed()
        Conversation.objects.filter(pk=chat.pk).update(created_at=timezone.now() - timedelta(days=400))
        Message.objects.filter(conversation=chat).update(created_at=timezone.now() - timedelta(days=400))
        remove_old_messages()
        self.assertFalse(Conversation.objects.filter(pk=chat.pk).exists())

    def test_an_export_by_address_finds_the_visitor_chat(self):
        from accounts.models import User as Account
        from privacy.export import export_person

        chat = self.send_confirmed(email="parent@example.com")
        services.write(chat, self.mentor, "Hello!", side=Side.TEAM)
        data = export_person(Account.objects.get(username="parent"))
        text = json.dumps(data, default=str)
        self.assertIn("Is there room for a 9-year-old?", text)
