from django.utils.functional import SimpleLazyObject

from . import access, services


def chats(request):
    """`chat_unread` for the nav's *Chats* link: {"family": chats with unread
    messages, "team": chats with families waiting for an answer}, from a small
    cache per account (conversations.services.unread_counts), worked out only
    when a template uses it."""
    user = getattr(request, "user", None)
    if user is None or not access.can_chat(user):
        return {"chat_unread": None}
    return {"chat_unread": SimpleLazyObject(lambda: services.unread_counts(user))}
