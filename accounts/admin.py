from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from core.audit import AuditHistoryAdminMixin, LogAccessAdminMixin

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


class GuardianshipInline(admin.TabularInline):
    model = Guardianship
    fk_name = "guardian"
    extra = 0
    autocomplete_fields = ["ninja"]


class OrganisationRoleInline(admin.TabularInline):
    """Granting/revoking here updates the account's staff status and groups
    (accounts.organisation) — don't set those by hand for these roles."""

    model = OrganisationRole
    extra = 0
    readonly_fields = ["granted_at"]


@admin.register(OrganisationRole)
class OrganisationRoleAdmin(admin.ModelAdmin):
    list_display = ["account", "role", "granted_at"]
    list_filter = ["role"]
    autocomplete_fields = ["account"]


@admin.register(AdminAccessGrant)
class AdminAccessGrantAdmin(admin.ModelAdmin):
    """Time-boxed access to the Django admin (DATA_MODEL.md §23), asked for
    and ended on the organisation dashboard (accounts.admin_access). An edit
    here skips its rules: it doesn't notify anyone, and staff status only
    follows at the next run of the closing job (the admin site itself
    checks the grant on every request)."""

    list_display = ["account", "started_at", "expires_at", "ended_at", "end_reason"]
    list_filter = ["end_reason"]
    search_fields = ["account__username", "account__email", "reason"]
    raw_id_fields = ["account", "ended_by"]


@admin.register(OrganisationInvitation)
class OrganisationInvitationAdmin(admin.ModelAdmin):
    """Invitations to organisation roles (DATA_MODEL.md §23), sent, resent
    and withdrawn on the organisation dashboard's People pages
    (accounts.invitations). An edit here skips its rules: no mail goes out,
    and the link's token is only a hash (a new link is sent from People)."""

    list_display = ["email", "name", "created_at", "expires_at", "accepted_at", "withdrawn_at"]
    search_fields = ["email", "name"]
    raw_id_fields = ["invited_by", "accepted_by"]


@admin.register(GuardianInvitation)
class GuardianInvitationAdmin(admin.ModelAdmin):
    """Invitations to become a child's guardian (DATA_MODEL_PRIVACY.md §27),
    sent, resent and withdrawn on the child's page by a parent or legal
    guardian (accounts.guardian_invitations). An edit here skips its rules:
    no mail goes out, the other guardians aren't told, and the link's token
    is only a hash (a new link is sent from the child's page)."""

    list_display = ["email", "ninja", "relation", "created_at", "expires_at", "accepted_at", "withdrawn_at"]
    search_fields = ["email", "ninja__name", "ninja__family_name"]
    raw_id_fields = ["ninja", "invited_by", "accepted_by"]


@admin.register(SignInRequirement)
class SignInRequirementAdmin(admin.ModelAdmin):
    """The organisation's sign-in policy, set day to day on the organisation
    dashboard (/manage/security/, accounts/manage.py). Here for fixing it by
    hand: e.g. lowering a level that locks people out."""

    list_display = ["role", "level", "required_from", "updated_at", "updated_by"]
    raw_id_fields = ["updated_by"]


@admin.register(User)
class UserAdmin(LogAccessAdminMixin, AuditHistoryAdminMixin, BaseUserAdmin):
    list_display = ["username", "email", "first_name", "last_name", "account_type", "is_staff"]
    list_filter = ["account_type", "is_staff", "is_active", "awaiting_confirmation", "preferred_language"]
    fieldsets = BaseUserAdmin.fieldsets + (
        (
            "CoderDojo",
            {
                "fields": (
                    "account_type",
                    "phone",
                    "preferred_language",
                    "postal_code",
                    "must_change_password",
                    "awaiting_confirmation",
                )
            },
        ),
        ("Team-page profile", {"fields": ("display_name", "title", "bio", "photo", "show_on_team_pages")}),
        # For fixing a check by hand (reviews happen in the Background checks
        # list, applications.admin). The document itself isn't here: it's in
        # private storage and only read through download_background_check.
        (
            "Background check (fix by hand)",
            {
                "classes": ["collapse"],
                "fields": (
                    "background_check_status",
                    "background_check_requested_at",
                    "background_check_submitted_at",
                    "background_check_reviewed_at",
                    "background_check_expires_at",
                    "background_check_token",
                ),
            },
        ),
    )
    search_fields = ["username", "email", "first_name", "last_name"]
    # Not editable on the model (a secret the upload link is made from), so it
    # can only be shown here; asking to edit it broke the whole change page.
    readonly_fields = ["background_check_token"]
    inlines = [GuardianshipInline, OrganisationRoleInline]


class NinjaGuardianshipInline(admin.TabularInline):
    model = Guardianship
    fk_name = "ninja"
    extra = 0


@admin.register(Ninja)
class NinjaAdmin(LogAccessAdminMixin, AuditHistoryAdminMixin, admin.ModelAdmin):
    """On the site a child always has a guardian (family sign-up, Add a
    child). A child saved here without one, or left without one by deleting
    a guardianship or a guardian's account, is a manual fix: the automatic
    jobs leave it and its own login alone (the retention job,
    privacy.retention), so it stays until it's handled here."""

    list_display = ["name", "family_name", "date_of_birth", "gender", "home_dojo", "current_belt", "account"]
    list_filter = ["gender"]
    search_fields = ["name", "family_name"]
    inlines = [NinjaGuardianshipInline]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("belts__belt")

    @admin.display(description="Current belt")
    def current_belt(self, obj):
        return obj.current_belt or "—"
