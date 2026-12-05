"""Personal data in accounts' models (DATA_MODEL.md §16, `core.privacy_registry`)."""

from django.contrib.auth.hashers import make_password

from core.privacy_registry import Category, Computed, LegalBasis, Subject, anonymise, keep, personal, register

from .models import (
    AdminAccessGrant,
    GuardianInvitation,
    Guardianship,
    Ninja,
    OrganisationInvitation,
    OrganisationRole,
    SignInRequirement,
    User,
)

FAMILY_AND_TEAM = (
    "The family (every guardian, and the child's own login); the team of a dojo the child signs up at; "
    "the organisation (Django admin)"
)

register(
    User,
    subjects={Subject.ACCOUNT: "pk", Subject.CHILD: "ninja"},
    visible_when="show_on_team_pages",
    purpose="The account: logging in, and reaching the person it belongs to",
    legal_basis=LegalBasis.CONTRACT,
    retention="account",
    seen_by="The account holder; the organisation (Django admin); their name also to the teams they work with",
    fields={
        # The account row stays when other rows point at it (a past
        # session's team, a belt awarded), as "Former member #id".
        "username": anonymise(Category.IDENTITY, "former-{pk}"),
        "first_name": anonymise(Category.IDENTITY, "Former member"),
        "last_name": anonymise(Category.IDENTITY, "#{pk}"),
        ("email", "phone", "postal_code", "preferred_language"): personal(Category.IDENTITY),
        "account_type": keep(Category.IDENTITY, "tells an anonymised ninja login from an adult one in statistics"),
        "date_joined": keep(Category.IDENTITY, "sign-up statistics"),
        "is_active": anonymise(Category.IDENTITY, False),
        ("is_staff", "is_superuser", "groups", "user_permissions"): anonymise(
            Category.IDENTITY,
            False,
            purpose="Access to the management side (organisation roles)",
            legal_basis=LegalBasis.LEGITIMATE_INTEREST,
        ),
        "password": anonymise(
            Category.SECURITY, Computed("an unusable password", lambda user: make_password(None)), export=False
        ),
        ("last_login", "must_change_password", "login_method", "awaiting_confirmation"): personal(Category.SECURITY),
        ("display_name", "title", "bio", "photo", "show_on_team_pages"): personal(
            Category.PUBLIC_PROFILE,
            purpose="The profile on the team pages of the dojos they're on",
            legal_basis=LegalBasis.CONSENT,
            seen_by="Everyone, while show_on_team_pages is on; otherwise the account holder and the organisation",
        ),
        (
            "background_check_status",
            "background_check_requested_at",
            "background_check_submitted_at",
            "background_check_reviewed_at",
            "background_check_expires_at",
        ): personal(
            Category.CRIMINAL,
            purpose="Letting only volunteers with a clean criminal-record extract work with children",
            legal_basis=LegalBasis.LEGITIMATE_INTEREST,
            retention="background_check",
            seen_by="The account holder; the organisation's background-check reviewers",
        ),
        # Deleted as soon as a reviewer decides; never exported.
        "background_check_document": personal(
            Category.CRIMINAL,
            export=False,
            purpose="The criminal-record extract, until a reviewer decides",
            legal_basis=LegalBasis.LEGITIMATE_INTEREST,
            retention="background_check",
            seen_by="The organisation's background-check reviewers",
        ),
        "background_check_token": personal(
            Category.SECURITY,
            export=False,
            purpose="The upload link for the criminal-record extract",
            retention="background_check",
        ),
    },
    not_personal=["id"],
)

register(
    Ninja,
    subjects={Subject.CHILD: "pk"},
    purpose="The family's children: signing them up for sessions and following their progress",
    legal_basis=LegalBasis.CONTRACT,
    retention="child",
    seen_by=FAMILY_AND_TEAM,
    fields={
        # Kept anonymised, so the sessions the child came to keep their numbers.
        "name": anonymise(Category.CHILD, "Former ninja #{pk}"),
        "family_name": personal(Category.CHILD),
        "gender": anonymise(Category.CHILD, "unspecified"),
        ("date_of_birth", "photo", "account"): personal(Category.CHILD),
        ("home_dojo", "member_since"): keep(Category.CHILD, "a dojo's member numbers"),
        "allergies_notes": personal(
            Category.SPECIAL,
            purpose="Keeping the child safe at a session (allergies, medical notes)",
            legal_basis=LegalBasis.CONSENT,
            seen_by=(
                "The family; the champion of a dojo, on the attendance list of a session the child has a confirmed "
                "place at; the organisation (Django admin)"
            ),
        ),
    },
    not_personal=["id"],
)

register(
    Guardianship,
    subjects={Subject.ACCOUNT: "guardian", Subject.CHILD: "ninja"},
    purpose="Who may manage a child and gets their mail",
    legal_basis=LegalBasis.CONTRACT,
    retention="child",
    seen_by="The family; the organisation (Django admin)",
    fields={
        ("guardian", "ninja", "relation", "created_at"): personal(Category.CHILD),
        # The guardian's consent to the child's details choosing which mail
        # the family gets (accounts.consent), and the wording agreed to.
        ("consent_given_at", "consent_wording_version"): personal(
            Category.PROFILING,
            purpose="Using the child's details to choose which mail the family gets (segments)",
            legal_basis=LegalBasis.CONSENT,
        ),
    },
    not_personal=["id"],
)

register(
    OrganisationRole,
    subjects={Subject.ACCOUNT: "account"},
    purpose="Access to the management side",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="organisation_role",
    seen_by="The organisation (Django admin)",
    fields={("account", "role", "granted_at"): personal(Category.IDENTITY)},
    not_personal=["id"],
)

register(
    AdminAccessGrant,
    subjects={Subject.ACCOUNT: "account"},
    purpose="Time-boxed access to the Django admin: who had it, when and why",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="admin_access",
    seen_by="The account holder; the organisation's admins (organisation dashboard, Django admin)",
    fields={
        # Not `security` (that's for secrets): the account holder may see their own requests.
        ("account", "reason", "started_at", "expires_at", "ended_at", "end_reason"): personal(Category.IDENTITY),
        "ended_by": personal(Category.IDENTITY, export=False),
    },
    not_personal=["id"],
)

register(
    OrganisationInvitation,
    subjects={Subject.EMAIL: "email", Subject.ACCOUNT: "accepted_by"},
    purpose="Inviting someone without an account to take organisation roles",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="organisation_invitation",
    seen_by="The organisation's admins (organisation dashboard, Django admin)",
    fields={
        ("email", "name", "accepted_by"): personal(Category.IDENTITY),
        "invited_by": personal(Category.IDENTITY, export=False),
    },
    not_personal=["id", "roles", "language", "token_hash", "created_at", "expires_at", "accepted_at", "withdrawn_at"],
)

register(
    GuardianInvitation,
    subjects={Subject.EMAIL: "email", Subject.ACCOUNT: "accepted_by", Subject.CHILD: "ninja"},
    purpose="Inviting another adult to become a child's guardian (a co-parent, a trusted adult)",
    legal_basis=LegalBasis.CONTRACT,
    retention="guardian_invitation",
    seen_by="The child's parents and legal guardians; the organisation (Django admin)",
    fields={
        ("email", "accepted_by"): personal(Category.IDENTITY),
        "ninja": personal(Category.CHILD),
        "invited_by": personal(Category.IDENTITY, export=False),
    },
    not_personal=[
        "id",
        "relation",
        "language",
        "token_hash",
        "created_at",
        "expires_at",
        "accepted_at",
        "withdrawn_at",
    ],
)

register(
    SignInRequirement,
    purpose="The organisation's sign-in policy per role",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="sign_in_policy",
    seen_by="The organisation (organisation dashboard, Django admin)",
    fields={
        "updated_by": keep(
            Category.IDENTITY,
            "who last changed the policy stays traceable; points at the anonymised account",
            export=False,
        ),
    },
    not_personal=["id", "role", "level", "required_from", "updated_at"],
)
