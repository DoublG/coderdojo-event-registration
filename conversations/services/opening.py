"""Opening a dojo chat, as the family or as the team."""

from django.utils.translation import gettext as _

from accounts.models import User
from dojos.models import Dojo

from .. import access
from ..models import Conversation, Participant, Side
from .base import ConversationError


def dojo_chat(dojo: Dojo, family: User) -> Conversation:
    """The family's chat with the dojo, made the first time it's needed,
    with the family's participant row."""
    conversation, _created = Conversation.objects.get_or_create(dojo=dojo, family=family, kind=Conversation.DOJO_CHAT)
    Participant.objects.get_or_create(conversation=conversation, user=family, defaults={"side": Side.FAMILY})
    return conversation


def open_as_family(user: User, dojo: Dojo) -> Conversation:
    """`user` opens their chat with `dojo` (Message this dojo)."""
    if not access.can_open_with(user, dojo):
        raise ConversationError(_("You can't write to this dojo here."))
    return dojo_chat(dojo, user)


def open_as_team(user: User, dojo: Dojo, family: User) -> Conversation:
    """A team member opens `family`'s chat with their dojo (Message the
    family): only a family the dojo may reach."""
    if not access.is_team(user, dojo):
        raise ConversationError(_("You can't write to families for this dojo."))
    if not access.is_reachable_family(dojo, family):
        raise ConversationError(_("This family isn't one of your dojo's families."))
    return dojo_chat(dojo, family)
