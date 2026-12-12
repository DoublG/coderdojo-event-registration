from django.contrib import admin

from core.admin_translations import TranslationAdminMixin
from core.audit import AuditHistoryAdminMixin
from geo.widgets import BelgiumGISModelAdmin

from .models import Dojo, DojoAccessGrant, DojoMembership, DojoQuestion


class DojoMembershipInline(admin.TabularInline):
    """A dojo's team. Setting a dojo's champion happens here (an active
    membership with role champion) — there's no Dojo.owner any more."""

    model = DojoMembership
    fk_name = "dojo"
    extra = 0
    fields = ["user", "role", "status", "joined_at", "left_at"]
    autocomplete_fields = ["user"]


class DojoQuestionInline(admin.TabularInline):
    """The dojo's default sign-up questions (events.questions.copy_defaults).
    Their texts in the dojo's other languages are edited on the question's
    own admin page. Editing here bypasses the maximum."""

    model = DojoQuestion
    extra = 0
    fields = ["position", "text"]
    show_change_link = True


@admin.register(Dojo)
class DojoAdmin(TranslationAdminMixin, AuditHistoryAdminMixin, BelgiumGISModelAdmin):
    list_display = ["name", "kind", "status", "municipality"]
    list_filter = ["kind", "status"]
    search_fields = ["name"]
    inlines = [DojoMembershipInline, DojoQuestionInline]


@admin.register(DojoMembership)
class DojoMembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "dojo", "role", "status", "joined_at"]
    list_filter = ["role", "status"]
    search_fields = ["user__username", "user__email", "dojo__name"]
    autocomplete_fields = ["user", "dojo"]


@admin.register(DojoAccessGrant)
class DojoAccessGrantAdmin(admin.ModelAdmin):
    """Temporary access for the organisation to a dojo's admin area
    (DATA_MODEL.md §34), asked for and ended on the organisation dashboard's
    Dojos pages (dojos.temporary_access). An edit here skips its rules: it
    notifies nobody, and the switcher only follows within five minutes
    (the admin area itself checks the grant on every request)."""

    list_display = ["account", "dojo", "started_at", "expires_at", "ended_at", "end_reason"]
    list_filter = ["end_reason"]
    search_fields = ["account__username", "account__email", "dojo__name", "reason"]
    raw_id_fields = ["account", "dojo", "ended_by"]


@admin.register(DojoQuestion)
class DojoQuestionAdmin(TranslationAdminMixin, admin.ModelAdmin):
    """A dojo's default sign-up question: new sessions start with a copy.
    The dojo team manages them on its Settings page (events.questions); an
    edit here bypasses the maximum."""

    list_display = ["text", "dojo", "position"]
    search_fields = ["text", "dojo__name"]
    raw_id_fields = ["dojo"]
