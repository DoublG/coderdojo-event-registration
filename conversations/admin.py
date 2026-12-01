"""The chat in the Django admin, for technical interventions (CLAUDE.md:
the admin always stays fully usable). An edit here bypasses
`conversations.services`: no rules are checked, nobody is told, and the
unread counts follow within a few minutes. Opening a chat is recorded in
the audit log (LogAccessAdminMixin), like reading a reported chat."""

from django.contrib import admin

from core.audit import LogAccessAdminMixin

from .models import (
    Attachment,
    ChatSettings,
    Conversation,
    Delivery,
    Mention,
    Message,
    Participant,
    Poll,
    PollOption,
    PollVote,
    Reaction,
    SavedMessage,
)


@admin.register(Conversation)
class ConversationAdmin(LogAccessAdminMixin, admin.ModelAdmin):
    list_display = ["id", "dojo", "family", "kind", "needs_answer", "last_message_at", "reported_at"]
    list_filter = ["kind", "needs_answer"]
    raw_id_fields = ["dojo", "family", "reported_by"]


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ["id", "conversation", "side", "author_name", "created_at", "deleted_at"]
    list_filter = ["side"]
    raw_id_fields = ["conversation", "author", "reply_to", "about_ninja", "about_event"]


@admin.register(Participant)
class ParticipantAdmin(admin.ModelAdmin):
    list_display = ["id", "conversation", "user", "side", "last_read_at", "muted_until"]
    raw_id_fields = ["conversation", "user"]


@admin.register(Reaction)
class ReactionAdmin(admin.ModelAdmin):
    list_display = ["id", "message", "user", "emoji"]
    raw_id_fields = ["message", "user"]


@admin.register(Delivery)
class DeliveryAdmin(admin.ModelAdmin):
    list_display = ["id", "message", "user", "outcome", "mail", "created_at"]
    list_filter = ["outcome"]
    raw_id_fields = ["message", "user", "mail"]


@admin.register(ChatSettings)
class ChatSettingsAdmin(admin.ModelAdmin):
    list_display = ["id", "user", "mail_frequency"]
    raw_id_fields = ["user"]


@admin.register(Mention)
class MentionAdmin(admin.ModelAdmin):
    list_display = ["id", "message", "user"]
    raw_id_fields = ["message", "user"]


@admin.register(Poll)
class PollAdmin(admin.ModelAdmin):
    list_display = ["id", "message", "multiple", "anonymous", "event", "closes_at"]
    raw_id_fields = ["message", "event"]


@admin.register(PollOption)
class PollOptionAdmin(admin.ModelAdmin):
    list_display = ["id", "poll", "text", "position", "availability"]
    raw_id_fields = ["poll"]


@admin.register(PollVote)
class PollVoteAdmin(admin.ModelAdmin):
    list_display = ["id", "option", "user", "created_at"]
    raw_id_fields = ["option", "user"]


@admin.register(SavedMessage)
class SavedMessageAdmin(admin.ModelAdmin):
    list_display = ["id", "user", "message", "remind_at", "reminded_at"]
    raw_id_fields = ["user", "message"]


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    list_display = ["id", "message", "name", "content_type", "size", "created_at"]
    raw_id_fields = ["message"]
