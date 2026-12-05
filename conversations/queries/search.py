"""Searching every chat someone may read."""

from accounts.models import User

from .. import access
from ..models import Conversation, Message
from .lists import family_chats, family_groups, team_space_chats

SEARCH_LIMIT = 50


def readable_conversation_ids(user: User) -> list[int]:
    """Every chat `user` may read, for search: their family's dojo chats and
    groups, and as a team member the dojo chats and groups of their dojos and
    the team chats they're in."""
    ids = set(family_chats(user).values_list("pk", flat=True))
    ids |= set(family_groups(user).values_list("pk", flat=True))
    team_ids = access.team_dojo_ids(user)
    ids |= set(
        Conversation.objects.filter(
            dojo_id__in=team_ids,
            kind__in=[Conversation.DOJO_CHAT, Conversation.VISITOR_CHAT, *Conversation.GROUP_KINDS],
        ).values_list("pk", flat=True)
    )
    ids |= set(team_space_chats(user).values_list("pk", flat=True))
    return list(ids)


def search(
    user: User,
    text: str,
    *,
    conversation_id: int | None = None,
    author: str = "",
    with_files: bool = False,
) -> list[Message]:
    """Messages `user` may read whose text contains `text` (case doesn't
    matter), newest first: never a deleted or scheduled one, never a chat
    they can't open. A plain search on the text: messages are kept a year,
    so a full-text index isn't needed (and InnoDB's only sees committed rows)."""
    ids = readable_conversation_ids(user)
    if conversation_id is not None:
        ids = [pk for pk in ids if pk == conversation_id]
    if not ids:
        return []
    found = Message.objects.filter(
        conversation_id__in=ids, deleted_at__isnull=True, send_at__isnull=True
    ).select_related("conversation__dojo", "conversation__family")
    text = text.strip()
    if text:
        found = found.filter(body__icontains=text)
    if author.strip():
        found = found.filter(author_name__icontains=author.strip())
    if with_files:
        found = found.filter(attachments__isnull=False).distinct()
    if not (text or author.strip() or with_files):
        return []
    return list(found.order_by("-created_at", "-pk")[:SEARCH_LIMIT])
