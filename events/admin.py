from django.contrib import admin

from core.admin_translations import TranslationAdminMixin
from core.audit import AuditHistoryAdminMixin
from geo.widgets import BelgiumGISModelAdmin

from .models import (
    Badge,
    Belt,
    Event,
    EventQuestion,
    NinjaBadge,
    NinjaBelt,
    NinjaEngagement,
    NinjaEngagementChange,
    Registration,
    RegistrationAnswer,
    RegistrationCancellation,
    SessionNotice,
    TeamAttendance,
    TeamInvitation,
)


class EventQuestionInline(admin.TabularInline):
    """The session's yes/no sign-up questions (events.questions). Their
    texts in the dojo's other languages are edited on the question's own
    admin page. Editing here bypasses the maximum per session."""

    model = EventQuestion
    extra = 0
    fields = ["position", "text"]
    show_change_link = True


class RegistrationAnswerInline(admin.TabularInline):
    """The family's answers to the session's sign-up questions."""

    model = RegistrationAnswer
    extra = 0


@admin.register(Event)
class EventAdmin(TranslationAdminMixin, AuditHistoryAdminMixin, BelgiumGISModelAdmin):
    list_display = ["name", "dojo", "start_time", "status", "audience"]
    list_filter = ["status", "audience"]
    search_fields = ["name", "dojo__name"]
    inlines = [EventQuestionInline]


@admin.register(Registration)
class RegistrationAdmin(admin.ModelAdmin):
    inlines = [RegistrationAnswerInline]


@admin.register(EventQuestion)
class EventQuestionAdmin(TranslationAdminMixin, admin.ModelAdmin):
    """A session's yes/no sign-up question. The dojo team manages them on
    the event's page (events.questions); an edit here bypasses the
    maximum per session."""

    list_display = ["text", "event", "position"]
    search_fields = ["text", "event__name"]
    raw_id_fields = ["event"]


@admin.register(RegistrationAnswer)
class RegistrationAnswerAdmin(admin.ModelAdmin):
    """A family's yes/no answer for one child's registration."""

    list_display = ["registration", "question", "answer", "answered_at"]
    list_filter = ["answer"]
    raw_id_fields = ["registration", "question"]


@admin.register(Badge)
class BadgeAdmin(TranslationAdminMixin, admin.ModelAdmin):
    list_display = ["name", "kind", "threshold", "grants_belt"]
    list_filter = ["kind"]
    filter_horizontal = ["dojos"]


@admin.register(Belt)
class BeltAdmin(TranslationAdminMixin, admin.ModelAdmin):
    list_display = ["level", "name", "colour"]


@admin.register(NinjaBadge)
class NinjaBadgeAdmin(admin.ModelAdmin):
    """One-off badges are awarded from the dojo's attendance list and
    milestones follow attendance (events.awards), where the rules are
    enforced. Editable here only to fix a mistake by hand, which bypasses
    those rules."""

    list_display = ["ninja", "badge", "earned_date", "progress_current", "progress_total", "awarded_by"]
    list_filter = ["badge"]


@admin.register(NinjaBelt)
class NinjaBeltAdmin(admin.ModelAdmin):
    """Append-only history in normal use: belts are awarded from the dojo's
    attendance list (events.awards), where the rules are enforced. Editable
    here only to fix a mistake by hand, which bypasses those rules."""

    list_display = ["ninja", "belt", "awarded_on", "awarded_by_label"]
    list_filter = ["belt"]


@admin.register(NinjaEngagement)
class NinjaEngagementAdmin(admin.ModelAdmin):
    """The nightly engagement snapshot (events.engagement). Rebuilt every
    night, so an edit here only lasts until the next rebuild."""

    list_display = ["ninja", "dojo", "stage", "attended_180d", "offered_180d", "missed_in_a_row", "last_attended"]
    list_filter = ["stage", "computed_on"]
    search_fields = ["ninja__name", "ninja__family_name"]


@admin.register(RegistrationCancellation)
class RegistrationCancellationAdmin(admin.ModelAdmin):
    """The cancellation log (append-only in normal use: accounts.views.cancel_registration)."""

    list_display = ["cancelled_at", "ninja", "event", "was_waitlisted", "cancelled_by"]
    list_filter = ["was_waitlisted"]
    search_fields = ["ninja__name", "ninja__family_name", "event__name"]


@admin.register(SessionNotice)
class SessionNoticeAdmin(TranslationAdminMixin, admin.ModelAdmin):
    """The mails a session's team sent its families about a change (append-only in
    normal use: events.notices). Editing a row here changes the record, never a
    mail already sent."""

    list_display = ["sent_at", "event", "kind", "audience", "recipients", "sent_by"]
    list_filter = ["kind", "audience"]
    search_fields = ["event__name", "event__dojo__name", "subject"]
    raw_id_fields = ["event", "sent_by"]


@admin.register(NinjaEngagementChange)
class NinjaEngagementChangeAdmin(admin.ModelAdmin):
    """Stage changes between nightly rebuilds (append-only in normal use)."""

    list_display = ["changed_on", "ninja", "from_stage", "to_stage"]
    list_filter = ["to_stage", "from_stage", "changed_on"]
    search_fields = ["ninja__name", "ninja__family_name"]


@admin.register(TeamInvitation)
class TeamInvitationAdmin(admin.ModelAdmin):
    """Invitations to run a session and their answers (events.session_team).
    An edit here bypasses that module: setting one to accepted doesn't put
    the person on the session's team (`Event.team`, on the Event page), and
    nobody gets a mail."""

    list_display = ["event", "membership", "status", "invited_by", "invited_at", "answered_at"]
    list_filter = ["status"]
    search_fields = ["event__name", "membership__user__first_name", "membership__user__last_name"]
    raw_id_fields = ["event", "membership", "invited_by"]


@admin.register(TeamAttendance)
class TeamAttendanceAdmin(admin.ModelAdmin):
    """Who of a session's team was there (the attendance list, insurance).
    Set on the dojo's attendance page; an edit here bypasses that page's
    check that the person is on the session's team."""

    list_display = ["event", "membership", "attended", "marked_at", "marked_by"]
    list_filter = ["attended"]
    search_fields = ["event__name", "membership__user__first_name", "membership__user__last_name"]
    raw_id_fields = ["event", "membership", "marked_by"]
