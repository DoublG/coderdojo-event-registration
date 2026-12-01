"""Keep the team chats' members in step with the team (DATA_MODEL_MESSAGES.md
§32): `#team` with the dojo's team, a session's channel with its team, and
anyone who left the team out of every team chat. After commit, so a team
change that's rolled back changes nothing. A background check that lapses
needs no signal: `conversations.access` checks it on every read."""

from django.db import transaction
from django.db.models.signals import m2m_changed, post_delete, post_save


def _membership_changed(sender, instance, **kwargs):
    from . import services

    dojo_id = instance.dojo_id
    transaction.on_commit(lambda: services.sync_dojo(dojo_id))


def _session_team_changed(sender, instance, action, **kwargs):
    if action not in {"post_add", "post_remove", "post_clear"}:
        return
    from . import services
    from .models import Conversation

    event_id = instance.pk

    def sync():
        for conversation in Conversation.objects.filter(
            event_id=event_id, follows=Conversation.SESSION_TEAM
        ).select_related("dojo", "event"):
            services.sync_members(conversation)

    transaction.on_commit(sync)


def connect() -> None:
    from dojos.models import DojoMembership
    from events.models import Event

    post_save.connect(_membership_changed, sender=DojoMembership, dispatch_uid="conversations-membership-saved")
    post_delete.connect(_membership_changed, sender=DojoMembership, dispatch_uid="conversations-membership-deleted")
    m2m_changed.connect(_session_team_changed, sender=Event.team.through, dispatch_uid="conversations-session-team")
