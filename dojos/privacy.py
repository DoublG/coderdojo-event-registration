"""Personal data in dojos' models (DATA_MODEL.md §16, `core.privacy_registry`)."""

from core.privacy_registry import Category, LegalBasis, Subject, keep, personal, register, register_not_personal

from .models import Dojo, DojoAccessGrant, DojoMembership, DojoQuestion

register(
    Dojo,
    purpose="A dojo's public page and how families reach it",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="published",
    seen_by="Everyone, while the dojo is active; its team; the organisation",
    fields={
        # Often the champion's own address or number.
        ("email", "phone", "address", "location"): personal(Category.CONTACT_PUBLIC),
        "created_by": keep(Category.IDENTITY, "points at the anonymised account of the dojo's founder"),
    },
    not_personal=[
        "id",
        "translations",
        "name",
        "municipality",
        "province",
        "status",
        "kind",
        "waitlist_mode",
        "icon",
        "tagline",
        "description",
        "schedule_description",
        "min_age",
        "max_age",
        "visit_notes",
        "languages",
        "pathways",
    ],
)

register(
    DojoMembership,
    subjects={Subject.ACCOUNT: "user", Subject.CHILD: "user__ninja"},
    purpose="Who is on a dojo's team, in which role, and who ran past sessions",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="team",
    seen_by="The dojo's team; everyone for a profile shown on the team pages; the organisation",
    fields={
        # Kept with the anonymised account: past sessions' teams (Event.team)
        # and awarded belts point at the membership.
        ("user", "role", "status", "joined_at", "left_at", "created_at"): keep(
            Category.IDENTITY, "past sessions' teams and awards point at it; the account is anonymised"
        ),
        ("requested_by", "decided_by"): keep(Category.IDENTITY, "points at the anonymised account", export=False),
        "promoted_by": keep(
            Category.IDENTITY, "points at a membership, itself kept with an anonymised account", export=False
        ),
    },
    not_personal=["id", "dojo"],
)

register(
    DojoAccessGrant,
    subjects={Subject.ACCOUNT: "account"},
    purpose="Temporary access for the organisation to a dojo's admin area: who had it, for which dojo, when and why",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="admin_access",
    seen_by="The account holder; the dojo's champion (a notification); the organisation's admins (organisation "
    "dashboard, Django admin)",
    fields={
        ("account", "reason", "started_at", "expires_at", "ended_at", "end_reason"): personal(Category.IDENTITY),
        "ended_by": personal(Category.IDENTITY, export=False),
    },
    not_personal=["id", "dojo"],
)

register_not_personal(DojoQuestion, "a default yes/no sign-up question the dojo team writes, its own text")
