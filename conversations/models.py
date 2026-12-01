"""Chat between a dojo and its families (DATA_MODEL_MESSAGES.md, §32).

Phase 1 builds the **dojo chat**: one chat per dojo and family account,
read by the family and by the dojo's whole team (its active champion and
mentors with `dojos.access.MESSAGE_FAMILIES`), never by one volunteer alone.
Later phases add the other kinds of chat (Announcements, announcement groups,
team channels, direct messages between team members) with their own
migrations.

Every change goes through `conversations.services`; who may read or write is
`conversations.access`.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Side(models.TextChoices):
    FAMILY = "family", _("Family")
    TEAM = "team", _("Dojo team")


class Conversation(models.Model):
    """One chat. A dojo chat (the only kind so far) is between `dojo` and
    `family`, one per pair."""

    DOJO_CHAT = "dojo_chat"
    KIND_CHOICES = [(DOJO_CHAT, _("Dojo chat"))]

    dojo = models.ForeignKey("dojos.Dojo", on_delete=models.CASCADE, related_name="conversations")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=DOJO_CHAT)
    family = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="dojo_chats",
        help_text="The family account of a dojo chat. Emptied when that account is erased; the nightly "
        "retention job then removes the chat.",
    )
    needs_answer = models.BooleanField(
        default=False, help_text="A dojo chat whose last message is the family's, until the team answers."
    )
    created_at = models.DateTimeField(default=timezone.now)
    last_message_at = models.DateTimeField(null=True, blank=True, db_index=True)
    reported_at = models.DateTimeField(null=True, blank=True)
    report_reason = models.TextField(blank=True)
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-last_message_at", "-pk"]
        # One dojo chat per dojo and family. MySQL has no conditional unique
        # constraints; kinds without a family leave it NULL, which MySQL never
        # counts as a duplicate.
        constraints = [
            models.UniqueConstraint(fields=["dojo", "family", "kind"], name="conversations_one_chat_per_family")
        ]

    def __str__(self) -> str:
        return f"Chat {self.pk}"


class Participant(models.Model):
    """Someone's own state in a chat: when they last read it and whether
    they muted it. The family gets one when its dojo chat starts; a team
    member the first time they open the chat (their access comes from their
    role, not from this row)."""

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chat_participations")
    side = models.CharField(max_length=10, choices=Side.choices)
    last_read_at = models.DateTimeField(null=True, blank=True)
    muted_until = models.DateTimeField(null=True, blank=True, help_text="No mail about this chat until then.")
    joined_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["conversation", "user"], name="conversations_one_participant_per_user")
        ]

    def __str__(self) -> str:
        return f"Participant {self.pk}"

    def is_muted(self, now=None) -> bool:
        return self.muted_until is not None and self.muted_until > (now or timezone.now())


class Message(models.Model):
    """One message. `author_name` is frozen when it's written, so it still
    shows who wrote it after the author left the team or was erased."""

    AUTHOR = "author"
    DOJO = "dojo"
    DELETED_BY_CHOICES = [(AUTHOR, _("Its author")), (DOJO, _("The dojo"))]

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    side = models.CharField(max_length=10, choices=Side.choices)
    author_name = models.CharField(max_length=150, blank=True)
    body = models.TextField(blank=True)
    reply_to = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="+", help_text="The quoted message."
    )
    about_ninja = models.ForeignKey(
        "accounts.Ninja", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    about_event = models.ForeignKey("events.Event", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    first_contact = models.BooleanField(
        default=False,
        help_text="A team message to a family that hadn't heard from the team or written in the last 30 days "
        "(counts towards the dojo's daily limit).",
    )
    created_at = models.DateTimeField(default=timezone.now)
    edited_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.CharField(max_length=10, choices=DELETED_BY_CHOICES, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["conversation", "created_at"], name="conversations_msg_timeline")]

    def __str__(self) -> str:
        return f"Message {self.pk}"

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None


class Reaction(models.Model):
    """One person's emoji on a message: one per person per message."""

    EMOJI = ["👍", "❤️", "😂", "😮", "😢", "🙏"]

    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="reactions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    emoji = models.CharField(max_length=8, choices=[(emoji, emoji) for emoji in EMOJI])
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user"], name="conversations_one_reaction_per_user")]

    def __str__(self) -> str:
        return f"Reaction {self.pk}"


class Delivery(models.Model):
    """Whether a recipient of a message was told about it, and how: what the
    team sees under its messages ("Mailed at 10:52", "Not notified"), and
    what the mail jobs (`conversations.announce`) work from."""

    PENDING = "pending"  # not decided yet: the mail waits MESSAGES_MAIL_DELAY_MINUTES
    MAILED = "mailed"  # a mail went out (or was queued): `mail` says whether it arrived
    SUMMARY = "summary"  # in tonight's summary
    NOT_NOTIFIED = "not_notified"  # muted, or the account switched message mail off
    READ = "read"  # read on the site before a mail was due
    OUTCOME_CHOICES = [
        (PENDING, _("Waiting")),
        (MAILED, _("Mailed")),
        (SUMMARY, _("In tonight's summary")),
        (NOT_NOTIFIED, _("Not notified")),
        (READ, _("Read in time")),
    ]

    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="deliveries")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    outcome = models.CharField(max_length=20, choices=OUTCOME_CHOICES, default=PENDING)
    mail = models.ForeignKey(
        "mailing.EmailMessage", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user"], name="conversations_one_delivery_per_user")]
        indexes = [models.Index(fields=["outcome", "created_at"], name="conversations_delivery_due")]

    def __str__(self) -> str:
        return f"Delivery {self.pk}"


class ChatSettings(models.Model):
    """How often someone wants mail about new messages, when they want it at
    all (whether they do is the `messages` mail category's preference)."""

    EACH = "each"
    DAILY = "daily"
    FREQUENCY_CHOICES = [(EACH, _("Each new message")), (DAILY, _("Once a day"))]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chat_settings")
    mail_frequency = models.CharField(max_length=10, choices=FREQUENCY_CHOICES, default=EACH)

    def __str__(self) -> str:
        return f"Chat settings {self.pk}"
