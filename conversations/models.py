"""Chat between a dojo and its families (DATA_MODEL_MESSAGES.md, §32).

- **Dojo chat** (phase 1): one chat per dojo and family account, read by the
  family and by the dojo's whole team (its active champion and mentors with
  `dojos.access.MESSAGE_FAMILIES`), never by one volunteer alone.
- **Team channel** (phase 2): adults on the dojo's team only, read by its
  joined members. `#team` follows the whole team, a session's channel its
  team (`follows`); the others are picked by whoever made them.
- **Direct message** (phase 2): two to eight team members, read by them
  only (not even the champion). Never a family, never a youth mentor.
- **Announcements** (phase 3): every family of the dojo, kept in step;
  only the team posts, families read and answer privately in their own
  dojo chat (`Message.answers`). One per dojo.
- **Announcement group** (phase 3): a session's families (kept in step with
  its bookings, `include_waiting` for the waiting list) or families the team
  picked. The same rules as Announcements.
- **Visitor chat**: someone without an account who wrote to the dojo from
  its page (`conversations.visitors`): read and answered by the dojo's whole
  team like a dojo chat; the visitor gets the answers by email and answers
  by email. One per dojo and email address.
Families never see each other: no member list, no answers of others.

Every change goes through `conversations.services`; who may read or write is
`conversations.access`.
"""

from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# A session's team channel turns read-only this long after the session, and
# goes (with its messages) after REMOVE_AFTER_DAYS.
CLOSE_AFTER_DAYS = 30
REMOVE_AFTER_DAYS = 90


class Side(models.TextChoices):
    FAMILY = "family", _("Family")
    TEAM = "team", _("Dojo team")


class Conversation(models.Model):
    """One chat. A dojo chat (the only kind so far) is between `dojo` and
    `family`, one per pair."""

    DOJO_CHAT = "dojo_chat"
    TEAM_CHANNEL = "team_channel"
    DIRECT = "direct"
    ANNOUNCEMENTS = "announcements"
    ANNOUNCEMENT_GROUP = "announcement_group"
    VISITOR_CHAT = "visitor_chat"
    KIND_CHOICES = [
        (DOJO_CHAT, _("Dojo chat")),
        (TEAM_CHANNEL, _("Team channel")),
        (DIRECT, _("Direct message")),
        (ANNOUNCEMENTS, _("Announcements")),
        (ANNOUNCEMENT_GROUP, _("Announcement group")),
        (VISITOR_CHAT, _("Visitor")),
    ]
    TEAM_KINDS = (TEAM_CHANNEL, DIRECT)
    GROUP_KINDS = (ANNOUNCEMENTS, ANNOUNCEMENT_GROUP)

    # What a team channel keeps its members in step with.
    MANUAL = "manual"
    DOJO_TEAM = "dojo_team"
    SESSION_TEAM = "session_team"
    DOJO_FAMILIES = "dojo_families"
    SESSION_FAMILIES = "session_families"
    FOLLOWS_CHOICES = [
        (MANUAL, _("Picked members")),
        (DOJO_TEAM, _("The whole team")),
        (SESSION_TEAM, _("A session's team")),
        (DOJO_FAMILIES, _("Every family of the dojo")),
        (SESSION_FAMILIES, _("A session's families")),
    ]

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
    title = models.CharField(max_length=80, blank=True, help_text="A team channel's name.")
    description = models.TextField(blank=True)
    follows = models.CharField(max_length=20, choices=FOLLOWS_CHOICES, default=MANUAL)
    include_waiting = models.BooleanField(
        default=False, help_text="A session's families group: the families on its waiting list too."
    )
    event = models.ForeignKey(
        "events.Event",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="team_chats",
        help_text="The session whose team a session channel follows.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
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
    # A visitor chat's visitor (`conversations.visitors`): no account, only
    # what they typed in the form and confirmed from their mailbox.
    visitor_name = models.CharField(max_length=100, blank=True)
    # NULL, not "", outside visitor chats: MySQL never counts NULLs as duplicates
    # in the one-chat-per-visitor constraint below.
    visitor_email = models.EmailField(  # noqa: DJ001
        max_length=254, null=True, blank=True, help_text="A visitor chat's address, lowercase. Empty otherwise."
    )
    visitor_language = models.CharField(max_length=10, blank=True, help_text="The language the visitor wrote in.")
    visitor_blocked_at = models.DateTimeField(
        null=True, blank=True, help_text="The team blocked the address: nothing more from it reaches the dojo."
    )
    visitor_stopped_at = models.DateTimeField(
        null=True, blank=True, help_text="The visitor asked for no more mail from this chat."
    )

    class Meta:
        ordering = ["-last_message_at", "-pk"]
        # One dojo chat per dojo and family, one visitor chat per dojo and
        # address. MySQL has no conditional unique constraints; the other
        # kinds leave family and visitor_email NULL, which MySQL never counts
        # as a duplicate.
        constraints = [
            models.UniqueConstraint(fields=["dojo", "family", "kind"], name="conversations_one_chat_per_family"),
            models.UniqueConstraint(
                fields=["dojo", "kind", "visitor_email"], name="conversations_one_chat_per_visitor"
            ),
        ]

    def __str__(self) -> str:
        return f"Chat {self.pk}"

    @property
    def is_team_chat(self) -> bool:
        return self.kind in self.TEAM_KINDS

    @property
    def is_group(self) -> bool:
        """Announcements or an announcement group: the team posts, families read."""
        return self.kind in self.GROUP_KINDS

    @property
    def is_visitor_chat(self) -> bool:
        return self.kind == self.VISITOR_CHAT

    @property
    def is_closed(self) -> bool:
        """A session's channel or families group is read-only from 30 days
        after the session; a visitor chat once the team blocked the address."""
        if self.kind == self.VISITOR_CHAT:
            return self.visitor_blocked_at is not None
        return bool(
            self.follows in (self.SESSION_TEAM, self.SESSION_FAMILIES)
            and self.event_id
            and self.event.end_time < timezone.now() - timedelta(days=CLOSE_AFTER_DAYS)
        )


class Participant(models.Model):
    """Someone's own state in a chat: when they last read it and whether
    they muted it. The family gets one when its dojo chat starts; a team
    member the first time they open the chat (their access comes from their
    role, not from this row)."""

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chat_participations")
    side = models.CharField(max_length=10, choices=Side.choices)
    # Team chats: a member who left (or was taken off the team); their messages stay.
    left_at = models.DateTimeField(null=True, blank=True)
    is_admin = models.BooleanField(default=False, help_text="May rename a team channel and pick its members.")
    opted_out = models.BooleanField(
        default=False, help_text="A family that left Announcements or a group itself: never added back."
    )
    # Someone's own list: up to three chats pinned on top; an archived chat
    # is out of the way until a new message comes in.
    pinned = models.BooleanField(default=False)
    archived = models.BooleanField(default=False)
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
    # Team chats: a reply in the thread under `thread_root` (Slack's threads);
    # `also_to_channel` shows it in the chat itself too.
    thread_root = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True, related_name="thread_replies"
    )
    also_to_channel = models.BooleanField(default=False)
    # A family's private answer in its dojo chat to a message of Announcements
    # or an announcement group (shown quoted).
    answers = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="private_answers"
    )
    # Team chats: sent later. Until then only its author sees it (`services.publish_due`).
    send_at = models.DateTimeField(null=True, blank=True, db_index=True)
    pinned_at = models.DateTimeField(null=True, blank=True)
    pinned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    first_contact = models.BooleanField(
        default=False,
        help_text="A team message to a family that hadn't heard from the team or written in the last 30 days "
        "(counts towards the dojo's daily limit).",
    )
    # Answered by email (`conversations.replies`): marked "By email", with the
    # mail it answers ("In reply to: <subject>") when the reply named it.
    by_email = models.BooleanField(default=False)
    in_reply_to_mail = models.ForeignKey(
        "mailing.EmailMessage", on_delete=models.SET_NULL, null=True, blank=True, related_name="chat_replies"
    )
    attachments_dropped = models.PositiveSmallIntegerField(
        default=0, help_text="Files attached to the reply by email, which aren't kept."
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


class Mention(models.Model):
    """`@name` in a team chat message: tells them even when they muted the
    chat. `@channel` writes one per member."""

    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="mentions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user"], name="conversations_one_mention_per_user")]

    def __str__(self) -> str:
        return f"Mention {self.pk}"


class Delivery(models.Model):
    """Whether a recipient of a message was told about it, and how: what the
    team sees under its messages ("Mailed at 10:52", "Not notified"), and
    what the mail jobs (`conversations.announce`) work from."""

    PENDING = "pending"  # not decided yet: the mail waits MESSAGES_MAIL_DELAY_MINUTES
    MAILED = "mailed"  # a mail went out (or was queued): `mail` says whether it arrived
    SUMMARY = "summary"  # in tonight's summary
    NOT_NOTIFIED = "not_notified"  # muted, or the account switched message mail off
    READ = "read"  # read on the site before a mail was due
    PUSHED = "pushed"  # a push reached one of their devices: no mail (`pushed_at`)
    OUTCOME_CHOICES = [
        (PENDING, _("Waiting")),
        (PUSHED, _("Pushed")),
        (MAILED, _("Mailed")),
        (SUMMARY, _("In tonight's summary")),
        (NOT_NOTIFIED, _("Not notified")),
        (READ, _("Read in time")),
    ]

    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="deliveries")
    # Empty for the visitor of a visitor chat, who has no account: told at
    # the chat's `visitor_email`.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    outcome = models.CharField(max_length=20, choices=OUTCOME_CHOICES, default=PENDING)
    # A picked announcement group's message to a family that hadn't heard from
    # the dojo in 30 days: counts towards MESSAGES_TEAM_FIRST_PER_DAY.
    first_contact = models.BooleanField(default=False)
    mail = models.ForeignKey(
        "mailing.EmailMessage", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # When a push reached one of the recipient's devices (`conversations.push`).
    pushed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user"], name="conversations_one_delivery_per_user")]
        indexes = [models.Index(fields=["outcome", "created_at"], name="conversations_delivery_due")]

    def __str__(self) -> str:
        return f"Delivery {self.pk}"


class VisitorRequest(models.Model):
    """A message someone without an account wrote to a dojo from its page,
    waiting until they confirm it from their mailbox
    (`conversations.visitors`). Only then does it reach the dojo, as a
    message in the visitor chat; the request is deleted then, or
    `visitors.REQUEST_HOURS` after it was made."""

    dojo = models.ForeignKey("dojos.Dojo", on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=100)
    email = models.EmailField(max_length=254)
    language = models.CharField(max_length=10, blank=True)
    body = models.TextField()
    # SHA-256 of the confirmation link's token: the link itself is only in the mail.
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    def __str__(self) -> str:
        return f"Visitor request {self.pk}"


class PushSubscription(models.Model):
    """One device (a browser) that turned on notifications for the chat:
    what the browser's push service gave us (Web Push, RFC 8030/8291).
    Removed when the push service says it's gone (404/410), when its owner
    removes it, or after `FAILURE_LIMIT` failed pushes in a row."""

    FAILURE_LIMIT = 10

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.URLField(max_length=1000)
    # The endpoint's SHA-256, unique: MySQL can't index a long URL whole.
    endpoint_hash = models.CharField(max_length=64, unique=True)
    p256dh = models.CharField(max_length=200, help_text="The device's public key (base64url).")
    auth = models.CharField(max_length=50, help_text="The device's authentication secret (base64url).")
    device_label = models.CharField(max_length=100, blank=True, help_text='For example "Firefox on Android".')
    created_at = models.DateTimeField(default=timezone.now)
    last_used_at = models.DateTimeField(null=True, blank=True)
    failures = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["-created_at", "pk"]

    def __str__(self) -> str:
        return f"Push subscription {self.pk}"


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


class Poll(models.Model):
    """A poll in a team chat message (phase 2): its question is the message's
    text. An availability poll is about a session (`event`): Yes / Maybe /
    No, and its yes answers can be put on the session's team."""

    message = models.OneToOneField(Message, on_delete=models.CASCADE, related_name="poll")
    multiple = models.BooleanField(default=False, help_text="More than one answer allowed.")
    anonymous = models.BooleanField(default=False, help_text="Nobody sees who answered what, only the counts.")
    event = models.ForeignKey(
        "events.Event",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="An availability poll's session.",
    )
    closes_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"Poll {self.pk}"

    def is_closed(self, now=None) -> bool:
        return self.closes_at is not None and self.closes_at <= (now or timezone.now())


class PollOption(models.Model):
    YES = "yes"
    MAYBE = "maybe"
    NO = "no"
    AVAILABILITY_CHOICES = [(YES, _("Yes")), (MAYBE, _("Maybe")), (NO, _("No"))]

    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="options")
    text = models.CharField(max_length=120)
    position = models.PositiveSmallIntegerField(default=0)
    # An availability poll's options: which is which, whatever their text's language.
    availability = models.CharField(max_length=10, choices=AVAILABILITY_CHOICES, blank=True)

    class Meta:
        ordering = ["position", "pk"]

    def __str__(self) -> str:
        return f"Poll option {self.pk}"


class PollVote(models.Model):
    option = models.ForeignKey(PollOption, on_delete=models.CASCADE, related_name="votes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["option", "user"], name="conversations_one_vote_per_option")]

    def __str__(self) -> str:
        return f"Poll vote {self.pk}"


class SavedMessage(models.Model):
    """A team chat message someone saved for later, with an optional
    reminder that brings it back as a notification (phase 2)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_messages")
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="+")
    remind_at = models.DateTimeField(null=True, blank=True, db_index=True)
    reminded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "message"], name="conversations_one_save_per_user")]
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return f"Saved message {self.pk}"


def _private_storage():
    from applications.storage import get_private_storage

    return get_private_storage()


class Attachment(models.Model):
    """A file in a team chat message (phase 2): a PDF, JPEG or PNG of at most
    10 MB (`core.uploads.validate_document_upload`), images rebuilt without
    their metadata. In private storage, served only by
    `conversations.views.chat_file` to whoever may read the chat; never in a
    chat with a family. The file goes with its row."""

    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(storage=_private_storage, upload_to="chat/%Y/%m/")
    name = models.CharField(max_length=200)
    size = models.PositiveIntegerField(default=0)
    content_type = models.CharField(max_length=50)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self) -> str:
        return f"Attachment {self.pk}"

    @property
    def is_image(self) -> bool:
        return self.content_type in {"image/jpeg", "image/png"}


def _delete_attachment_file(sender, instance, **kwargs):
    if instance.file:
        name, storage = instance.file.name, instance.file.storage
        from django.db import transaction

        transaction.on_commit(lambda: storage.delete(name))


models.signals.post_delete.connect(
    _delete_attachment_file, sender=Attachment, dispatch_uid="conversations-attachment-file"
)
