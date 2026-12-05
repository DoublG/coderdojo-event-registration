"""Telling the open chat apps: `_broadcast` over the channel layer on commit (best effort), and who reads a chat."""

import asyncio
from typing import TYPE_CHECKING, Any

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

from .. import access
from ..models import Conversation, Message
from .base import logger
from .team import group_families, members
from .unread import clear_unread

if TYPE_CHECKING:
    from collections.abc import Iterable


def _readers(conversation: Conversation) -> list[int]:
    """Everyone who reads `conversation`: its family and the dojo's team, or a
    team chat's members."""
    if conversation.is_team_chat:
        return list(members(conversation).values_list("pk", flat=True))
    team = list(access.team_members(conversation.dojo).values_list("pk", flat=True))
    if conversation.is_group:
        return [*group_families(conversation).values_list("pk", flat=True), *team]
    return [*([conversation.family_id] if conversation.family_id else []), *team]


def _on_commit_update(message: Message) -> None:
    conversation = message.conversation
    readers = _readers(conversation)
    transaction.on_commit(lambda: _broadcast(conversation.pk, message.pk, readers, new=False))


def _after_change(conversation_id: int, message_id: int, readers: "Iterable[int]", *, new: bool) -> None:
    readers = list(readers)
    clear_unread(*readers)
    _broadcast(conversation_id, message_id, readers, new=new)


def _broadcast(conversation_id: int, message_id: int, readers: "Iterable[int]", *, new: bool) -> None:
    """Best effort: a channel layer that's down never fails the change (the
    next page load shows it)."""
    try:
        layer = get_channel_layer()
        if layer is None:
            return
        event = {"type": "chat.change", "conversation": conversation_id, "message": message_id, "new": new}
        async_to_sync(_send_to_groups)(layer, [f"chat_user_{user_id}" for user_id in set(readers)], event)
    except Exception:  # noqa: BLE001 - live updates are a nicety, never a failure
        logger.warning("conversations: live update failed", exc_info=True)


async def _send_to_groups(layer: Any, groups: list[str], event: dict[str, Any]) -> None:
    """One trip into the event loop for every reader, the sends side by
    side: a dojo's Announcements has every family of the dojo as a reader,
    and one `async_to_sync` per reader cost about 7 ms each (CAPACITY.md)."""
    await asyncio.gather(*(layer.group_send(group, event) for group in groups))
