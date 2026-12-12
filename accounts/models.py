from datetime import date

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.contrib.gis.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext_lazy as _

from applications.storage import get_private_storage
from core.uploads import ICON_SIDE, UploadedImageField, validate_document_upload


class User(AbstractUser):
    """Every login: a normal adult account or a ninja's own login
    (account_type). Parents are adult accounts with Guardianship rows to
    their ninjas; champions and mentors are adult accounts with dojo
    memberships (dojos.DojoMembership) and an approved application
    (applications.Application). There are no role subclasses
    (DATA_MODEL.md §10)."""

    # How the account logs in (DATA_MODEL.md §24), the account holder's own
    # choice: a password, or a login link mailed each time
    # (accounts/login_links.py). An account on LINK has no usable password.
    # Two-step login works the same on top of either.
    LOGIN_PASSWORD = "password"  # noqa: S105 (a login method's name, not a password)
    LOGIN_LINK = "link"
    LOGIN_METHOD_CHOICES = [(LOGIN_PASSWORD, "Password"), (LOGIN_LINK, "Login link by email")]
    login_method = models.CharField(
        max_length=10,
        choices=LOGIN_METHOD_CHOICES,
        default=LOGIN_PASSWORD,
        help_text="Password, or a login link mailed each time (then the account has no usable password). "
        "Changed by the account holder on Sign-in security (accounts/login_links.py).",
    )

    # A public sign-up's account waits for its address to be confirmed
    # (accounts/activation.py, DATA_MODEL.md §33): inactive until the mailed
    # link is opened. Tells such an account from one switched off by hand.
    awaiting_confirmation = models.BooleanField(
        default=False,
        help_text="Signed up but the email address isn't confirmed yet: the account stays inactive until the "
        "mailed link is opened, and is deleted 7 days after sign-up otherwise (accounts/activation.py).",
    )

    must_change_password = models.BooleanField(
        default=False,
        help_text="Forces a password change on next login (e.g. set by an admin who reset it). "
        "Enforced by accounts.middleware.ForcePasswordChangeMiddleware.",
    )

    # The account's *current* Belgian background check (uittreksel model 2,
    # Artikel 596.2 — see applications.models.ARTICLE_596_2_TEXT). Only
    # needed to become a champion or mentor: a parent using the site never
    # goes through it. Every review decision is also appended to
    # applications.BackgroundCheckHistory (who decided, when); the flow
    # itself lives in applications.services. A valid check is what lets
    # champion/mentor memberships grant dojo access (dojos.access) — a
    # lapsed one removes that access, never the login.
    CHECK_NOT_REQUESTED = "not_requested"
    CHECK_REQUESTED = "requested"
    CHECK_SUBMITTED = "submitted"
    CHECK_VALIDATED = "validated"
    CHECK_REJECTED = "rejected"
    CHECK_STATUS_CHOICES = [
        (CHECK_NOT_REQUESTED, "Not requested yet"),
        (CHECK_REQUESTED, "Requested — waiting on the account holder"),
        (CHECK_SUBMITTED, "Submitted — awaiting review"),
        (CHECK_VALIDATED, "Validated"),
        (CHECK_REJECTED, "Rejected"),
    ]
    background_check_status = models.CharField(
        max_length=20,
        choices=CHECK_STATUS_CHOICES,
        default=CHECK_NOT_REQUESTED,
    )
    background_check_token = models.UUIDField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        help_text="Set when a check is requested; builds the emailed upload link.",
    )
    background_check_document = models.FileField(
        upload_to="background_checks/",
        storage=get_private_storage,
        validators=[validate_document_upload],
        null=True,
        blank=True,
        help_text="The uploaded uittreksel uit het strafregister, model 2 (Artikel 596.2). Only "
        "readable by a reviewer (applications.can_review_background_checks) via the "
        "protected download view — never a public media URL. Deleted as soon as a "
        "decision is made; only the decision is kept.",
    )
    background_check_requested_at = models.DateTimeField(null=True, blank=True)
    background_check_submitted_at = models.DateTimeField(null=True, blank=True)
    background_check_reviewed_at = models.DateTimeField(null=True, blank=True)
    background_check_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Set on validation; the check must be redone after this date.",
    )

    # The redesign's two account types (DATA_MODEL.md §10): a normal adult
    # account, or a ninja's own login. One table for both, so login and
    # every link to "an account" stay a single foreign key.
    ADULT = "adult"
    NINJA = "ninja"
    # An API client's technical account (api.models.DojoApiClient): never
    # logs in, never a person; it's who marked what through the API.
    SERVICE = "service"
    ACCOUNT_TYPE_CHOICES = [(ADULT, "Adult"), (NINJA, "Ninja"), (SERVICE, "API client (technical)")]
    account_type = models.CharField(max_length=10, choices=ACCOUNT_TYPE_CHOICES, default=ADULT)
    phone = models.CharField(max_length=30, blank=True, default="")
    preferred_language = models.CharField(
        max_length=10,
        choices=settings.LANGUAGES,
        blank=True,
        default="",
        help_text="The language mails are sent in. Set from the site's language at sign-up; "
        "empty means the default (English).",
    )
    postal_code = models.CharField(
        max_length=4,
        blank=True,
        default="",
        help_text="Belgian postcode where the family lives (geo.Municipality.postal_code). Used to "
        "tell families about dojos and sessions near them, never shown publicly.",
    )

    # The team-page profile: shown wherever this person appears on a dojo's
    # team (dojos.DojoMembership), and shared by every dojo they're on.
    display_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="How this person is named on team pages; defaults to their full name.",
    )
    title = models.CharField(max_length=200, blank=True, default="", help_text='e.g. "Software engineer"')
    bio = models.TextField(blank=True, default="")
    photo = UploadedImageField(upload_to="profiles/", max_side=ICON_SIDE, null=True, blank=True)
    show_on_team_pages = models.BooleanField(
        default=True,
        help_text="Uncheck to keep this person off the public team pages.",
    )

    def _get_session_auth_hash(self, secret=None):
        """Django's session check covers the password; this also covers the
        email address, so changing either logs the account out everywhere
        else (accounts.email_change, DATA_MODEL.md §22). The session that
        makes the change keeps itself with update_session_auth_hash."""
        return salted_hmac(
            "accounts.User.get_session_auth_hash",
            f"{self.password}\x00{(self.email or '').strip().lower()}",
            secret=secret,
            algorithm="sha256",
        ).hexdigest()

    @property
    def is_ninja(self):
        return self.account_type == self.NINJA

    @property
    def is_service(self):
        return self.account_type == self.SERVICE

    @property
    def uses_login_link(self):
        return self.login_method == self.LOGIN_LINK

    @property
    def team_name(self):
        """The name shown on team pages: display_name, else full name
        (first name only for a ninja), else the username."""
        if self.display_name:
            return self.display_name
        name = self.first_name if self.is_ninja else self.get_full_name()
        return name or self.get_username()

    @property
    def background_check_valid(self):
        """A validated check that hasn't expired — needed for champion/mentor
        dojo access (dojos.access)."""
        return (
            self.background_check_status == self.CHECK_VALIDATED
            and self.background_check_expires_at is not None
            and self.background_check_expires_at > timezone.now()
        )

    @property
    def background_check_can_upload(self):
        """Whether the account can upload a (new) document right now: a check
        was requested or rejected, or a validated one has expired."""
        if self.background_check_status in (self.CHECK_REQUESTED, self.CHECK_REJECTED):
            return True
        return self.background_check_status == self.CHECK_VALIDATED and not self.background_check_valid


NINJA_MIN_AGE, NINJA_MAX_AGE = 7, 17


def age_on(date_of_birth, day):
    had_birthday = (day.month, day.day) >= (date_of_birth.month, date_of_birth.day)
    return day.year - date_of_birth.year - (0 if had_birthday else 1)


def ninja_birth_date_error(date_of_birth):
    """A user-facing message if `date_of_birth` doesn't make a ninja
    (a child aged 7–17 today), else None. A missing date is fine here —
    whether it's required is up to the form."""
    if date_of_birth is None:
        return None
    if not NINJA_MIN_AGE <= age_on(date_of_birth, date.today()) <= NINJA_MAX_AGE:
        return _("Ninjas are %(min)s to %(max)s years old — check the date of birth.") % {
            "min": NINJA_MIN_AGE,
            "max": NINJA_MAX_AGE,
        }
    return None


class NinjaQuerySet(models.QuerySet):
    def of_guardian(self, user):
        """The ninjas `user` is a parent/guardian of (via Guardianship)."""
        return self.filter(guardianships__guardian=user).distinct()

    def signable_by(self, user):
        """The ninjas `user` can sign up for sessions: an adult account's
        children, or a ninja's own login itself (DATA_MODEL.md §17)."""
        if user.is_ninja:
            return self.filter(account=user)
        return self.of_guardian(user)


class Ninja(models.Model):
    """A child aged 7–17 who visits a dojo (DATA_MODEL.md nomenclature).
    Not a login: a parent can give them one (`account`, a ninja-type User).
    The age rule applies when a date of birth is entered or changed, so a
    ninja who has since turned 18 can still be edited."""

    GIRL = "girl"
    BOY = "boy"
    OTHER = "other"
    UNSPECIFIED = "unspecified"
    GENDER_CHOICES = [(GIRL, _("Girl")), (BOY, _("Boy")), (OTHER, _("Other")), (UNSPECIFIED, _("Prefer not to say"))]

    # The child's first name; `full_name` adds the family name. Family pages
    # say just the first name in sentences; the dojo team's lists, the API and
    # anything a child is picked from show the full name, so two children with
    # the same first name stay apart.
    name = models.CharField("first name", max_length=200)
    family_name = models.CharField(max_length=200, blank=True, default="")
    gender = models.CharField(
        max_length=12,
        choices=GENDER_CHOICES,
        default=UNSPECIFIED,
        help_text="Optional, never shown publicly. Used to let families know about girls' sessions "
        "(Event.audience), never to restrict who can sign up.",
    )
    account = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ninja",
        limit_choices_to={"account_type": "ninja"},
        help_text="The child's own login (an account of type ninja) — set only if a parent has allowed it.",
    )

    date_of_birth = models.DateField(null=True, blank=True)
    home_dojo = models.ForeignKey(
        "dojos.Dojo", on_delete=models.SET_NULL, null=True, blank=True, related_name="home_ninjas"
    )
    member_since = models.DateField(null=True, blank=True)
    allergies_notes = models.TextField(
        blank=True,
        default="",
        help_text="Allergies or other notes from the family (health data). Shown to the champion only, on the "
        "attendance list of a session the child has a confirmed place at.",
    )
    photo = UploadedImageField(upload_to="participants/", max_side=ICON_SIDE, null=True, blank=True)

    objects = NinjaQuerySet.as_manager()

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        return f"{self.name} {self.family_name}".strip()

    @property
    def age(self):
        if not self.date_of_birth:
            return None
        return age_on(self.date_of_birth, date.today())

    def clean(self):
        stored = Ninja.objects.filter(pk=self.pk).values_list("date_of_birth", flat=True).first() if self.pk else None
        if self.date_of_birth != stored and (error := ninja_birth_date_error(self.date_of_birth)):
            raise ValidationError({"date_of_birth": error})

    @property
    def youth_mentor_memberships(self):
        """The dojo teams this child is an active youth mentor on (through
        their own login), dojo loaded."""
        if not self.account_id:
            return []
        return list(self.account.dojo_memberships.filter(role="youth_mentor", status="active").select_related("dojo"))

    @property
    def current_belt(self):
        """The highest belt in this ninja's belt history (events.NinjaBelt),
        or None. Reads `belts.all()` so a prefetch of `belts__belt` covers it."""
        awards = list(self.belts.all())
        return max(awards, key=lambda a: a.belt.level).belt if awards else None


class GuardianshipManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("guardian", "ninja")


class Guardianship(models.Model):
    """Links a parent's (adult) account to a ninja they're responsible for.
    Replaces the old Guardian account subclass: any adult account can have
    children, and a child can have more than one parent/guardian."""

    PARENT = "parent"
    LEGAL_GUARDIAN = "legal_guardian"
    OTHER = "other"
    RELATION_CHOICES = [(PARENT, _("Parent")), (LEGAL_GUARDIAN, _("Legal guardian")), (OTHER, _("Other"))]
    # The relations with parental responsibility (DATA_MODEL_PRIVACY.md §27):
    # only they give the consent, exercise the child's GDPR rights, invite or
    # remove guardians, and count for erasure. `relation` is never an access
    # level: every guardian manages the child the same way.
    RESPONSIBLE_RELATIONS = (PARENT, LEGAL_GUARDIAN)

    guardian = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="guardianships",
        limit_choices_to={"account_type": "adult"},
    )
    ninja = models.ForeignKey(Ninja, on_delete=models.CASCADE, related_name="guardianships")
    relation = models.CharField(max_length=20, choices=RELATION_CHOICES, default=PARENT)
    created_at = models.DateTimeField(auto_now_add=True)
    # The guardian's consent to the child's data being kept (accounts.consent).
    consent_given_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the guardian agreed to the child's data being kept; empty for links made before the "
        "consent was asked, or made in the admin.",
    )
    consent_wording_version = models.CharField(
        max_length=20, blank=True, default="", help_text="The wording agreed to (accounts.consent)."
    )

    objects = GuardianshipManager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["guardian", "ninja"], name="unique_guardianship")]

    def __str__(self):
        return f"{self.guardian} → {self.ninja}"

    @property
    def is_responsible(self):
        """Holds parental responsibility (a parent or legal guardian)."""
        return self.relation in self.RESPONSIBLE_RELATIONS


class OrganisationRoleManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("account")


class OrganisationRole(models.Model):
    """Access to the organisation's management side: the organisation
    dashboard's areas, and the Django admin when asked for (12 hours at a
    time, AdminAccessGrant; DATA_MODEL.md §23). Separate from being *listed*
    on the organisation's team page (content.OrganisationTeamMember): not
    everyone with access is listed, and vice versa.

    A role puts the account in the matching group, whose permissions are
    defined in accounts.organisation (kept in sync by the signals there —
    don't set these groups by hand; is_staff follows AdminAccessGrant)."""

    BOARD = "board"
    ADMIN = "admin"
    REVIEWER = "reviewer"
    ROLE_CHOICES = [(BOARD, "Board (read-only)"), (ADMIN, "Admin"), (REVIEWER, "Background-check reviewer")]

    account = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="organisation_roles",
        limit_choices_to={"account_type": "adult"},
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    granted_at = models.DateTimeField(auto_now_add=True)

    objects = OrganisationRoleManager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["account", "role"], name="unique_organisation_role")]
        # The organisation dashboard's areas (accounts.organisation.AREA_PERMISSIONS,
        # DATA_MODEL.md §23); Volunteers is the review permission on Application.
        permissions = [
            ("manage_communication", "Organisation dashboard: campaigns, journeys, segments and mail templates"),
            ("manage_public_site", "Organisation dashboard: promotions and sponsors"),
            ("manage_ninjas", "Organisation dashboard: awards"),
            ("manage_privacy", "Organisation dashboard: privacy (data export, deletion, email change)"),
            ("manage_security", "Organisation dashboard: sign-in security"),
            ("manage_people", "Organisation dashboard: people and their organisation roles"),
            ("manage_dojos", "Organisation dashboard: every dojo, its team, and temporary access to it"),
        ]

    def __str__(self):
        return f"{self.account} ({self.get_role_display()})"

    def clean(self):
        if self.account_id and self.account.is_ninja:
            raise ValidationError("Only an adult account can have an organisation role.")


class AdminAccessGrantQuerySet(models.QuerySet):
    def open(self, now=None):
        """Grants that let their account into the Django admin right now."""
        now = now or timezone.now()
        return self.filter(ended_at__isnull=True, started_at__lte=now, expires_at__gt=now)


AdminAccessGrantManager = models.Manager.from_queryset(AdminAccessGrantQuerySet)


class _AdminAccessGrantManager(AdminAccessGrantManager):
    def get_queryset(self):
        return super().get_queryset().select_related("account")


class AdminAccessGrant(models.Model):
    """Time-boxed access to the Django admin (DATA_MODEL.md §23): an
    organisation role no longer opens /admin/ by itself; its holder asks for
    it, with a reason, for `ADMIN_ACCESS_HOURS`. Made and ended only through
    accounts.admin_access, which also keeps `User.is_staff` in step; the
    admin site checks for an open grant on every request
    (pages.admin_site.AdminSite), so access stops at `expires_at` whatever
    the job that closes grants does. Recorded in the audit log. Superusers
    don't need one."""

    EXPIRED = "expired"
    ENDED = "ended"
    REVOKED = "revoked"
    ROLE_REMOVED = "role_removed"
    END_REASON_CHOICES = [
        (EXPIRED, _("Expired")),
        (ENDED, _("Ended early")),
        (REVOKED, _("Ended by an organisation admin")),
        (ROLE_REMOVED, _("Organisation role removed")),
    ]

    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="admin_access_grants")
    reason = models.CharField(max_length=300, help_text="Why the account holder asked for access.")
    started_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Who ended it early; empty when it expired.",
    )
    end_reason = models.CharField(max_length=20, choices=END_REASON_CHOICES, blank=True)

    objects = _AdminAccessGrantManager()

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.account} ({self.started_at:%Y-%m-%d %H:%M})"

    @property
    def is_open(self):
        now = timezone.now()
        return self.ended_at is None and self.started_at <= now < self.expires_at


class OrganisationInvitationQuerySet(models.QuerySet):
    def pending(self, now=None):
        """Not accepted, withdrawn or expired yet."""
        now = now or timezone.now()
        return self.filter(accepted_at__isnull=True, withdrawn_at__isnull=True, expires_at__gt=now)


class OrganisationInvitationManager(models.Manager.from_queryset(OrganisationInvitationQuerySet)):
    def get_queryset(self):
        return super().get_queryset().select_related("invited_by")


class OrganisationInvitation(models.Model):
    """An invitation to someone without an account to take organisation roles
    (DATA_MODEL.md §23). The person creates their own account from the
    mailed link (or logs in, if they made one since), and the roles are
    granted when an account with this same address accepts it. Made,
    resent, withdrawn and accepted only through accounts.invitations; the
    link's token is stored only as a hash."""

    email = models.EmailField()
    name = models.CharField(max_length=150, help_text="To recognise the invitation by; the mail greets them with it.")
    roles = models.JSONField(default=list, help_text="The OrganisationRole roles it grants.")
    language = models.CharField(max_length=10, blank=True, help_text="The invitation mail's language.")
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="organisation_invitations",
    )
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    objects = OrganisationInvitationManager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.email} ({self.created_at:%Y-%m-%d})"

    @property
    def is_pending(self):
        return self.accepted_at is None and self.withdrawn_at is None and self.expires_at > timezone.now()


class GuardianInvitationQuerySet(models.QuerySet):
    def pending(self, now=None):
        """Not accepted, withdrawn or expired yet."""
        now = now or timezone.now()
        return self.filter(accepted_at__isnull=True, withdrawn_at__isnull=True, expires_at__gt=now)


class GuardianInvitationManager(models.Manager.from_queryset(GuardianInvitationQuerySet)):
    def get_queryset(self):
        return super().get_queryset().select_related("ninja", "invited_by")


class GuardianInvitation(models.Model):
    """An invitation to another adult to become a child's guardian
    (DATA_MODEL_PRIVACY.md §27): a co-parent, or a trusted adult. Sent by a
    parent or legal guardian of the child; the link is accepted by an
    account with this same address (made from the link, or logged in), which
    then gets a Guardianship with `relation`. Every guardian of the child is
    told when it's sent and when it's accepted. Made, resent, withdrawn and
    accepted only through accounts.guardian_invitations; the link's token is
    stored only as a hash."""

    ninja = models.ForeignKey(Ninja, on_delete=models.CASCADE, related_name="guardian_invitations")
    email = models.EmailField()
    relation = models.CharField(max_length=20, choices=Guardianship.RELATION_CHOICES)
    language = models.CharField(max_length=10, blank=True, help_text="The invitation mail's language.")
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="guardian_invitations",
    )
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    objects = GuardianInvitationManager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.email} ({self.created_at:%Y-%m-%d})"

    @property
    def is_pending(self):
        return self.accepted_at is None and self.withdrawn_at is None and self.expires_at > timezone.now()


class SignInRequirementManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related("updated_by")


class SignInRequirement(models.Model):
    """The organisation's sign-in policy (DATA_MODEL.md §15): the minimum
    way an account holding `role` must log in, from `required_from` on (empty
    = right away). One row per role; a role without a row needs only a
    password. Set on the organisation dashboard (/manage/security/); applied
    by accounts.sign_in, which also says who holds which role. Ninja accounts
    and the API's technical accounts are never asked."""

    SUPERUSER = "superuser"
    ORGANISATION_ADMIN = "organisation_admin"
    ORGANISATION_BOARD = "organisation_board"
    REVIEWER = "reviewer"
    CHAMPION = "champion"
    MENTOR = "mentor"
    ADULT = "adult"
    ROLE_CHOICES = [
        (SUPERUSER, _("Superusers")),
        (ORGANISATION_ADMIN, _("Organisation admins")),
        (ORGANISATION_BOARD, _("Board members")),
        (REVIEWER, _("Background-check reviewers")),
        (CHAMPION, _("Champions")),
        (MENTOR, _("Mentors")),
        (ADULT, _("Every adult account (parents too)")),
    ]

    # In order of strength: a stronger level also meets a weaker one.
    PASSWORD = "password"  # noqa: S105 (a sign-in level's name, not a password)
    TWO_STEP = "two_step"
    PASSKEY = "passkey"
    LEVEL_CHOICES = [
        (PASSWORD, _("Password or login link (two-step login optional)")),
        (TWO_STEP, _("Two-step login (authenticator app or passkey)")),
        (PASSKEY, _("Two-step login with a passkey")),
    ]
    LEVELS = [PASSWORD, TWO_STEP, PASSKEY]

    role = models.CharField(max_length=20, choices=ROLE_CHOICES, unique=True)
    level = models.CharField(max_length=10, choices=LEVEL_CHOICES, default=PASSWORD)
    required_from = models.DateField(
        null=True,
        blank=True,
        help_text="From this day on the level is required; before it, the accounts see a notice. Empty = right away.",
    )
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    objects = SignInRequirementManager()

    class Meta:
        ordering = ["role"]

    def __str__(self):
        return f"{self.get_role_display()}: {self.get_level_display()}"

    @classmethod
    def strength(cls, level):
        return cls.LEVELS.index(level)
