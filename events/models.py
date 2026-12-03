from django.conf import settings
from django.contrib.gis.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.content_languages import OrganisationContent, TranslatableModel
from core.uploads import BANNER_SIDE, ICON_SIDE, UploadedImageField

MARKDOWN_HELP_TEXT = "Supports basic Markdown — # headings, **bold**, *italic*, links, lists."


class EventQuerySet(models.QuerySet):
    def visible(self):
        """What the public site (listings, the homepage widget, a dojo's own
        page) may show: not draft, and only for an `active` dojo — a draft,
        dormant or archived dojo's events are hidden with it. Both stay fully
        readable by the dojo's team via its admin events list; this only
        governs the public-facing side."""
        return self.exclude(status=Event.DRAFT).filter(dojo__status="active")

    def listed(self):
        """visible() without cancelled sessions: what lists, the dojo finder,
        a dojo's next session, promotions and reminders offer. A cancelled
        session's own page stays readable (visible()), marked as cancelled."""
        return self.visible().exclude(status=Event.CANCELLED)

    def held(self):
        """Sessions that took place or will: not drafts, not cancelled (what
        engagement, the year's figures and the activity segments count)."""
        return self.exclude(status__in=Event.NOT_HELD)

    def with_confirmed_count(self):
        """Adds `confirmed_count` (confirmed, non-waitlisted places), which
        Event.places_left then reads instead of running a query per event:
        for any list that shows the places left."""
        return self.annotate(
            confirmed_count=models.Count("registration", filter=models.Q(registration__waiting_list=False))
        )


class EventManager(models.Manager.from_queryset(EventQuerySet)):
    def get_queryset(self):
        return super().get_queryset().select_related("dojo__municipality")


class Event(TranslatableModel):
    DRAFT = "draft"
    OPEN = "open"
    CLOSED = "closed"
    CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (DRAFT, _("Draft")),
        (OPEN, _("Open")),
        (CLOSED, _("Closed")),
        (CANCELLED, _("Cancelled")),
    ]
    # Not a session that takes place: left out of engagement and the figures.
    NOT_HELD = (DRAFT, CANCELLED)

    TRANSLATABLE_FIELDS = ("name", "description")

    name = models.CharField(max_length=200)
    dojo = models.ForeignKey("dojos.Dojo", on_delete=models.CASCADE)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default=DRAFT,
        help_text="Draft: hidden from the public site while it's being put together. "
        "Open: visible, registrations open. Closed: visible, registrations closed — "
        "set manually, normally once attendance for the session has been checked. Cancelled: "
        "called off (events.services.cancel); its page says so, it's left out of lists, reminders "
        "and the engagement figures, and its registrations are kept.",
    )
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()

    places = models.IntegerField()
    # What happens when a place frees up (the same choices as
    # Dojo.waitlist_mode): copied from the dojo when the session is created
    # (save()), then the team can change it for this session alone.
    AUTO = "auto"
    MANUAL = "manual"
    WAITLIST_CHOICES = [(AUTO, _("Automatic")), (MANUAL, _("The team chooses"))]
    waitlist_mode = models.CharField(
        max_length=10,
        choices=WAITLIST_CHOICES,
        blank=True,
        default="",
        help_text="Automatic: a free place goes to the child waiting longest (the family is mailed). "
        "The team chooses: it stays free until the team gives it to a child on the waiting list. "
        "Blank on a new session: the dojo's waiting-list mode is copied in.",
    )
    # Optional window for signing up (an open session only): before the
    # first the sign-up isn't there yet, from the second on it's closed,
    # whatever the status says. Blank = no limit on that side.
    registration_opens_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Registrations open from this moment (blank: as soon as the session is open).",
    )
    registration_closes_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Registrations close at this moment (blank: only the status closes them).",
    )

    location = models.PointField(srid=4326, null=True, blank=True, spatial_index=False)
    venue_name = models.CharField(max_length=200, blank=True, default="", help_text='e.g. "Ghent Public Library"')
    image = UploadedImageField(
        upload_to="events/",
        max_side=BANNER_SIDE,
        null=True,
        blank=True,
        help_text="Banner shown on the homepage's Upcoming sessions card.",
    )

    description = models.TextField(blank=True, default="", help_text=MARKDOWN_HELP_TEXT)
    min_age = models.PositiveSmallIntegerField(null=True, blank=True)
    max_age = models.PositiveSmallIntegerField(null=True, blank=True)
    EVERYONE = "everyone"
    GIRLS = "girls"
    AUDIENCE_CHOICES = [(EVERYONE, _("Everyone")), (GIRLS, _("Girls' session"))]
    audience = models.CharField(
        max_length=10,
        choices=AUDIENCE_CHOICES,
        default=EVERYONE,
        help_text="Who the session is aimed at, shown as a label. It never restricts who can sign up.",
    )
    external_registration_url = models.URLField(
        blank=True,
        default="",
        help_text="Registrations happen on another website (e.g. Coolest Projects): the event page links "
        "there instead of showing the sign-up form, so the event has no registrations or "
        "attendance on this site.",
    )
    # NULL rather than blank when unset: MySQL has no partial unique index,
    # but a unique index allows any number of NULLs.
    external_ref = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="The session's key in the dojo's own planning (a spreadsheet row), set by the API's sync "
        "(POST /api/v1/events/sync): the next sync with the same key updates this session instead "
        "of adding one. Unique per dojo.",
    )
    team = models.ManyToManyField(
        "dojos.DojoMembership",
        blank=True,
        related_name="events",
        help_text="Who ran (or will run) this session: members of the dojo's team.",
    )
    pathways = models.ManyToManyField(
        "pathways.Pathway",
        blank=True,
        related_name="events",
        help_text="The pathways this session covers (optional; shown on its public page). "
        "Pre-filled from the dojo's; registrations pre-select these.",
    )

    ninjas = models.ManyToManyField("accounts.Ninja", through="Registration")

    # When the session first opened for sign-ups, and when families of its
    # dojo were told about it (the daily "new sessions" mail,
    # mailing.automated.announce_new_sessions).
    published_at = models.DateTimeField(null=True, blank=True, editable=False)
    announced_at = models.DateTimeField(null=True, blank=True, editable=False)

    objects = EventManager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["dojo", "external_ref"], name="event_unique_external_ref_per_dojo"),
        ]

    def save(self, *args, **kwargs):
        if not self.waitlist_mode:
            self.waitlist_mode = self.dojo.waitlist_mode or self.AUTO
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "waitlist_mode"}
        if self.status == self.OPEN and self.published_at is None:
            self.published_at = timezone.now()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "published_at"}
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.dojo})"

    def content_languages(self):
        """A session is given in, and written in, its dojo's languages."""
        return self.dojo.content_languages()

    @property
    def team_chooses_places(self):
        """The team gives a free place itself ("The team chooses"); a row
        saved without save() (bulk_create) and still blank is automatic."""
        return self.waitlist_mode == self.MANUAL

    @property
    def places_left(self):
        # Annotated by EventQuerySet.with_confirmed_count() on lists; a single
        # event counts its own (never remembered: a sign-up changes it).
        confirmed = self.__dict__.get("confirmed_count")
        if confirmed is None:
            confirmed = self.registration_set.filter(waiting_list=False).count()
        return self.places - confirmed

    @property
    def is_girls_session(self):
        return self.audience == self.GIRLS

    @property
    def registration_open(self):
        """Open for sign-ups right now: the status is open and now falls
        inside the registration window, if the team set one."""
        return self.status == self.OPEN and self.registration_window_state() == "open"

    def registration_window_state(self, now=None):
        """ "before", "open" or "after" the team's registration window (always
        "open" when none is set); the status isn't looked at."""
        now = now or timezone.now()
        if self.registration_opens_at and now < self.registration_opens_at:
            return "before"
        if self.registration_closes_at and now >= self.registration_closes_at:
            return "after"
        return "open"

    @property
    def registration_not_yet_open(self):
        """An open session whose registrations start later."""
        return self.status == self.OPEN and self.registration_window_state() == "before"

    @property
    def is_cancelled(self):
        return self.status == self.CANCELLED

    @property
    def registers_externally(self):
        return bool(self.external_registration_url)

    @property
    def external_registration_host(self):
        """The external sign-up site's name, for "Register on …" links."""
        from urllib.parse import urlsplit

        host = urlsplit(self.external_registration_url).hostname or ""
        return host.removeprefix("www.")


class Registration(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE)
    ninja = models.ForeignKey("accounts.Ninja", on_delete=models.CASCADE)
    waiting_list = models.BooleanField()
    position = models.IntegerField()

    # Tri-state: None = not yet marked, True = present, False = absent.
    attended = models.BooleanField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False, help_text="When the ninja was signed up.")
    pathways = models.ManyToManyField(
        "pathways.Pathway",
        blank=True,
        related_name="registrations",
        help_text="What this ninja works on at this session — usually a subset of the event's "
        "pathways, which it's pre-filled from.",
    )

    class Meta:
        # `position` is the event's own first-come-first-served queue —
        # see events.views.event_signup, which assigns it sequentially and
        # uses it to decide who's confirmed vs waitlisted.
        ordering = ["position"]
        unique_together = [("event", "ninja")]


class EventQuestionManager(models.Manager):
    def get_queryset(self):
        # content_languages() reads the event's dojo.
        return super().get_queryset().select_related("event__dojo")


class EventQuestion(TranslatableModel):
    """A yes/no question the dojo team asks families for each child they
    sign up for this session (DATA_MODEL.md §29), e.g. "Will your child
    bring their own laptop?". Yes/no only, at most MAX_QUESTIONS per
    session; the rules are in events.questions. Written in the dojo's
    languages, like the event itself."""

    TRANSLATABLE_FIELDS = ("text",)

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="questions")
    text = models.CharField(max_length=200, help_text="A question families answer with yes or no.")
    position = models.PositiveSmallIntegerField(default=0)

    objects = EventQuestionManager()

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return self.text

    def content_languages(self):
        return self.event.content_languages()


class RegistrationAnswerManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("question")


class RegistrationAnswer(models.Model):
    """A family's yes/no answer to one of the session's questions, for one
    child's registration. Saved with the registration (events.registrations
    .sign_up), deleted with it when the place is cancelled."""

    registration = models.ForeignKey(Registration, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(EventQuestion, on_delete=models.CASCADE, related_name="answers")
    answer = models.BooleanField()
    answered_at = models.DateTimeField(default=timezone.now)

    objects = RegistrationAnswerManager()

    class Meta:
        unique_together = [("registration", "question")]

    def __str__(self):
        return f"{self.question}: {'yes' if self.answer else 'no'}"


class RegistrationCancellationManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("ninja", "event__dojo")


class RegistrationCancellation(models.Model):
    """A cancelled place (append-only log). Cancelling still deletes the
    Registration, so places and the waiting list work as before; this keeps
    the fact for the engagement figures and segments."""

    ninja = models.ForeignKey("accounts.Ninja", on_delete=models.CASCADE, related_name="cancellations")
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="cancellations")
    was_waitlisted = models.BooleanField()
    signed_up_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(default=timezone.now)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    objects = RegistrationCancellationManager()

    def __str__(self):
        return f"{self.ninja} cancelled {self.event}"


class SessionNoticeManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("event__dojo")


class SessionNotice(TranslatableModel):
    """A mail the session's team sent to its families about a change
    (DATA_MODEL_NOTICES.md, §31): append-only, one row per notice sent, the
    mails themselves are EmailMessage rows (idempotency key
    `session_notice:<id>:<user>`). Sent only through events.notices."""

    VENUE_CHANGED = "venue_changed"
    TIME_CHANGED = "time_changed"
    PLACES_CHANGED = "places_changed"
    CANCELLED = "cancelled"
    MESSAGE = "message"
    KIND_CHOICES = [
        (VENUE_CHANGED, _("The venue changed")),
        (TIME_CHANGED, _("The date or times changed")),
        (PLACES_CHANGED, _("The number of places changed")),
        (CANCELLED, _("The session is cancelled")),
        (MESSAGE, _("A message of your own")),
    ]

    CONFIRMED = "confirmed"
    WAITING_LIST = "waiting_list"
    BOTH = "both"
    AUDIENCE_CHOICES = [
        (BOTH, _("Families with a place and those on the waiting list")),
        (CONFIRMED, _("Families with a place")),
        (WAITING_LIST, _("Families on the waiting list")),
    ]

    TRANSLATABLE_FIELDS = ("subject", "message")

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="notices")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    audience = models.CharField(max_length=20, choices=AUDIENCE_CHOICES, default=BOTH)
    subject = models.CharField(max_length=150, blank=True, help_text="Only for a message of the team's own.")
    message = models.TextField(
        blank=True, help_text="The team's own text: a note under a prepared mail, or the whole message."
    )
    changes = models.JSONField(
        default=dict,
        blank=True,
        help_text='What changed, as shown in the mail: {"venue": ["before", "after"]}; times as ISO strings.',
    )
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    sent_at = models.DateTimeField(default=timezone.now)
    recipients = models.PositiveIntegerField(default=0, help_text="Accounts it was queued for.")

    objects = SessionNoticeManager()

    class Meta:
        ordering = ["-sent_at", "-id"]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.event}"

    def content_languages(self):
        return self.event.content_languages()


class Belt(OrganisationContent):
    """A ninja's proficiency level: how skilled they are, not how often they
    came (that's a milestone Badge). One overall track, ordered by `level`;
    not linked to pathways (yet). A ninja's belts are an append-only history
    (NinjaBelt) and their current belt is the highest level in it."""

    TRANSLATABLE_FIELDS = ("name", "requirements")

    name = models.CharField(max_length=100, help_text='e.g. "Yellow belt".')
    level = models.PositiveSmallIntegerField(unique=True, help_text="Order on the track: 1 is the first belt.")
    colour = models.CharField(
        max_length=7, blank=True, default="", help_text='Hex colour for the belt swatch, e.g. "#f5c518".'
    )
    requirements = models.TextField(
        blank=True, default="", help_text="What a ninja must be able to do to get this belt."
    )
    icon = UploadedImageField(upload_to="belts/", max_side=ICON_SIDE, null=True, blank=True)

    class Meta:
        ordering = ["level"]

    def __str__(self):
        return self.name


class Badge(OrganisationContent):
    """An award a ninja can achieve: a one-off ("did the thing", e.g.
    attended a CoderDojo for Girls session) or a milestone reached by a
    count of sessions attended (e.g. the attendance wristbands). A
    milestone can optionally also grant a belt when it's reached."""

    ONE_OFF = "one_off"
    MILESTONE = "milestone"
    KIND_CHOICES = [(ONE_OFF, _("One-off")), (MILESTONE, _("Milestone"))]
    TRANSLATABLE_FIELDS = ("name", "description", "criteria")

    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=ONE_OFF)
    description = models.CharField(max_length=300, blank=True, default="")
    criteria = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text='One-off: what earns it, e.g. "Attend a CoderDojo for Girls session."',
    )
    threshold = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Milestone: how many sessions a ninja must attend to reach it.",
    )
    grants_belt = models.ForeignKey(
        Belt,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="granted_by_badges",
        help_text="Milestone (optional): reaching it also grants this belt.",
    )
    icon = UploadedImageField(upload_to="awards/", max_side=ICON_SIDE, null=True, blank=True)
    dojos = models.ManyToManyField(
        "dojos.Dojo",
        blank=True,
        related_name="restricted_badges",
        help_text="One-off only. Leave blank for any dojo's team to award it from the attendance list; pick "
        "specific dojos (e.g. the organisation dojo, for an award tied to one of its own events) to limit it to "
        "them. The organisation can always award it directly, from Assign awards, whichever dojos are picked here.",
    )

    class Meta:
        ordering = ["kind", "threshold", "name"]

    def __str__(self):
        return f"{self.name} ({self.threshold})" if self.kind == self.MILESTONE else self.name

    def clean(self):
        if self.kind == self.MILESTONE and not self.threshold:
            raise ValidationError({"threshold": "A milestone badge needs a threshold."})
        if self.kind == self.ONE_OFF and (self.threshold or self.grants_belt_id):
            raise ValidationError(_("Only milestone badges have a threshold or grant a belt."))


class NinjaBadgeManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("ninja", "badge")


class NinjaBadge(models.Model):
    """One ninja's progress on one badge. A one-off is earned or not, and is
    awarded by a dojo's active champion or mentor (events.awards.award_badge),
    recorded like a belt: the account and the membership they acted in. A
    milestone tracks attended sessions toward its threshold (see
    events.awards.sync_milestones) and is earned once it's reached; nobody
    awards it, so its awarded_* fields stay empty."""

    ninja = models.ForeignKey("accounts.Ninja", on_delete=models.CASCADE, related_name="badges")
    badge = models.ForeignKey(Badge, on_delete=models.CASCADE, related_name="ninja_badges")

    earned_date = models.DateField(null=True, blank=True, help_text="Blank if still in progress.")
    progress_current = models.PositiveIntegerField(null=True, blank=True, help_text="Milestone only.")
    progress_total = models.PositiveIntegerField(null=True, blank=True, help_text="Milestone only.")
    awarded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="badges_awarded",
        help_text="One-off only: who awarded it.",
    )
    awarded_as_membership = models.ForeignKey(
        "dojos.DojoMembership",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="badges_awarded",
        help_text="One-off only: the dojo team membership they awarded it as.",
    )
    note = models.CharField(max_length=300, blank=True, default="", help_text="Optional: what the ninja did.")

    objects = NinjaBadgeManager()

    class Meta:
        unique_together = [("ninja", "badge")]

    def __str__(self):
        return f"{self.ninja} - {self.badge}"


class NinjaBeltManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("ninja", "belt")


class NinjaBelt(models.Model):
    """One belt a ninja reached: an append-only history, never overwritten
    (the current belt is the highest level). Only an active champion or
    mentor can award one (events.awards.award_belt), recorded as both the
    account and the membership they acted in, plus that membership's role
    at the time (a role can change later, e.g. a champion handover).

    Both links are required when a belt is awarded; they're nullable only so
    the history survives the account or dojo being deleted."""

    ninja = models.ForeignKey("accounts.Ninja", on_delete=models.CASCADE, related_name="belts")
    belt = models.ForeignKey(Belt, on_delete=models.PROTECT, related_name="ninja_belts")
    awarded_on = models.DateField()
    awarded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="belts_awarded",
    )
    awarded_as_membership = models.ForeignKey(
        "dojos.DojoMembership",
        on_delete=models.SET_NULL,
        null=True,
        related_name="belts_awarded",
    )
    awarded_as_role = models.CharField(
        max_length=20, blank=True, default="", help_text="The membership's role when awarding."
    )
    note = models.CharField(max_length=300, blank=True, default="", help_text="Optional: what the ninja showed.")

    objects = NinjaBeltManager()

    class Meta:
        ordering = ["-awarded_on", "-id"]

    def __str__(self):
        return f"{self.ninja} - {self.belt}"

    @property
    def awarded_by_label(self):
        """ "Jan, as mentor of CoderDojo Ghent" (or as much of it as survives)."""
        membership = self.awarded_as_membership
        who = membership.name if membership else (self.awarded_by.get_full_name() if self.awarded_by else "")
        if not membership:
            return who
        role = str(dict(membership.ROLE_CHOICES).get(self.awarded_as_role or membership.role, "")).lower()
        return _("%(who)s, as %(role)s of %(dojo)s") % {"who": who, "role": role, "dojo": membership.dojo.name}


class NinjaEngagementManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("ninja", "dojo")


class NinjaEngagement(models.Model):
    """How a ninja comes to sessions, rebuilt every night by
    events.engagement.rebuild (DATA_MODEL.md §11, "Engagement snapshot").
    One row per ninja and dojo they came to in the last year, plus one
    overall row (dojo empty) measured at their main dojo. Only sessions
    meant for the ninja count as offered (age range; a girls' session only
    for girls). Never edited by hand in normal use: the next rebuild
    replaces it."""

    NEW = "new"
    REGULAR = "regular"
    OCCASIONAL = "occasional"
    AT_RISK = "at_risk"
    LAPSED = "lapsed"
    NEVER_ATTENDED = "never_attended"
    AGED_OUT = "aged_out"
    STAGE_CHOICES = [
        (NEW, _("New")),
        (REGULAR, _("Regular")),
        (OCCASIONAL, _("Occasional")),
        (AT_RISK, _("At risk")),
        (LAPSED, _("Lapsed")),
        (NEVER_ATTENDED, _("Never came")),
        (AGED_OUT, _("Aged out")),
    ]

    ninja = models.ForeignKey("accounts.Ninja", on_delete=models.CASCADE, related_name="engagement")
    dojo = models.ForeignKey(
        "dojos.Dojo",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        help_text="Empty: the ninja overall, measured at their main dojo.",
    )
    main_dojo = models.ForeignKey("dojos.Dojo", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES)
    first_attended = models.DateField(null=True, blank=True)
    last_attended = models.DateField(null=True, blank=True)
    attended_total = models.PositiveIntegerField(default=0)
    attended_180d = models.PositiveIntegerField(default=0)
    offered_180d = models.PositiveIntegerField(
        default=0, help_text="Sessions meant for the ninja, held in the window."
    )
    attendance_rate = models.FloatField(default=0)
    missed_in_a_row = models.PositiveIntegerField(default=0)
    no_shows_90d = models.PositiveIntegerField(default=0)
    has_upcoming = models.BooleanField(default=False)
    from_marked_attendance = models.BooleanField(
        default=True,
        help_text="False when some counted visits are confirmed places at sessions nobody marked.",
    )
    computed_on = models.DateField()

    objects = NinjaEngagementManager()

    class Meta:
        indexes = [models.Index(fields=["dojo", "stage"], name="events_engagement_stage_idx")]

    def __str__(self):
        return f"{self.ninja} @ {self.dojo or 'overall'}: {self.get_stage_display()}"


class NinjaEngagementChangeManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("ninja")


class NinjaEngagementChange(models.Model):
    """A change in a ninja's overall stage between two nightly rebuilds
    (append-only). What journeys trigger on: "became at risk this week",
    "came back after lapsing"."""

    ninja = models.ForeignKey("accounts.Ninja", on_delete=models.CASCADE, related_name="engagement_changes")
    from_stage = models.CharField(max_length=20, choices=NinjaEngagement.STAGE_CHOICES)
    to_stage = models.CharField(max_length=20, choices=NinjaEngagement.STAGE_CHOICES)
    changed_on = models.DateField()

    objects = NinjaEngagementChangeManager()

    class Meta:
        indexes = [models.Index(fields=["changed_on", "to_stage"], name="events_engagement_change_idx")]

    def __str__(self):
        return f"{self.ninja}: {self.from_stage} → {self.to_stage} ({self.changed_on})"


class TeamAttendanceManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("event", "membership__user")


class TeamAttendance(models.Model):
    """Whether someone on a session's team (`Event.team`: champion, mentors,
    youth mentors) was actually there, marked on the attendance list next
    to the ninjas. The record of who was present, for the insurance
    (DATA_MODEL.md §18). No row = not marked yet."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="team_attendance")
    membership = models.ForeignKey("dojos.DojoMembership", on_delete=models.CASCADE, related_name="attendance")
    attended = models.BooleanField(null=True, blank=True)
    marked_at = models.DateTimeField(auto_now=True)
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    objects = TeamAttendanceManager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "membership"], name="unique_team_attendance")]

    def __str__(self):
        return f"{self.membership.user} at {self.event.name}: {self.attended}"


class TeamInvitationManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("event__dojo", "membership__user", "membership__dojo")


class TeamInvitation(models.Model):
    """An invitation to run a session (DATA_MODEL.md §4, "Session team
    invitations"): picking someone on the session form invites them by
    mail, and only their *yes* puts them on `Event.team`, the team that's
    shown with the session. One row per session and person, reused when
    they're invited again. Changed only through `events.session_team`."""

    INVITED = "invited"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    WITHDRAWN = "withdrawn"
    STATUS_CHOICES = [
        (INVITED, _("Waiting for an answer")),
        (ACCEPTED, _("Accepted")),
        (DECLINED, _("Declined")),
        (WITHDRAWN, _("Withdrawn")),
    ]

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="team_invitations")
    membership = models.ForeignKey(
        "dojos.DojoMembership", on_delete=models.CASCADE, related_name="session_invitations"
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=INVITED)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    invited_at = models.DateTimeField(default=timezone.now)
    answered_at = models.DateTimeField(null=True, blank=True)

    objects = TeamInvitationManager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["event", "membership"], name="unique_team_invitation")]

    def __str__(self):
        return f"{self.membership.user} for {self.event.name}: {self.status}"

    @property
    def is_open(self):
        """Still to be answered: invited, and the session hasn't started or
        been cancelled."""
        return (
            self.status == self.INVITED
            and self.event.status != Event.CANCELLED
            and self.event.start_time > timezone.now()
        )
