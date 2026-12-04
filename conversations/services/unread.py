"""Unread counts per account, cached and cleared when a chat changes."""

from django.core.cache import cache

from accounts.models import User

from .base import UNREAD_CACHE_SECONDS


def _unread_key(user_id: int) -> str:
    return f"conversations:unread:{user_id}"


def clear_unread(*user_ids: int) -> None:
    cache.delete_many([_unread_key(user_id) for user_id in user_ids])


def unread_counts(user: User) -> dict[str, int]:
    """{"family": chats of the family with unread messages, "team": the
    team's chats with families that need an answer plus its unread team
    chats}, cached per account."""
    key = _unread_key(user.pk)
    cached: dict[str, int] | None = cache.get(key)
    if cached is not None:
        return cached
    from ..queries import family_unread_count, team_space_unread_count, team_waiting_count

    counts = {
        "family": family_unread_count(user),
        "team": team_waiting_count(user) + team_space_unread_count(user),
    }
    cache.set(key, counts, UNREAD_CACHE_SECONDS)
    return counts
