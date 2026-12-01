"""Live chat (DATA_MODEL_MESSAGES.md §32), wired like the admin side's
notification bell (notifications/consumers.py):

- ws://.../ws/chat/<conversation_id>/ — an open chat; ws://.../ws/chat/ — the
  chat list with no chat open (see routing.py). The page holds the socket on
  a hidden, never-swapped `<div ws-connect>` (conversations/chat.html), so
  no out-of-band swap ever tears down the socket that delivers it.
- Access is checked once, at `connect()`, the same 404-not-403 reasoning as
  `dojos.access.require_dojo_access`: someone who may not read the chat (or
  whose login doesn't meet the sign-in policy, read from the session since
  django_otp's middleware doesn't run here) gets the socket closed, so a
  guessed id doesn't even confirm the chat exists. Every event is checked
  again before anything is pushed, so a mentor who left the team stops
  getting a chat on a page that was already open.
- It joins the account's own group (`chat_user_<id>`), which
  `conversations.services` tells about every change in a chat the account
  reads. For each event it re-renders what changed fresh from the database
  and pushes it as htmx out-of-band fragments, which htmx-ext-ws swaps with
  no client-side code: the chat's row in the list and, in the open chat, a
  new bubble at the bottom or a changed bubble in place. A new message pushed
  to the open chat counts as read. The author's own new message isn't pushed
  back: the send already put it on their page.

Rendered without a request, in the page's language (the language cookie):
the bubbles' forms carry no CSRF token of their own, so the chat page sends
it as an htmx header, as the management shell does for the bell.
"""

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.template.loader import render_to_string
from django.utils import translation


def _language(scope) -> str:
    cookie = (scope.get("cookies") or {}).get(settings.LANGUAGE_COOKIE_NAME, "")
    codes = {code for code, _name in settings.LANGUAGES}
    return cookie if cookie in codes else settings.LANGUAGE_CODE


@database_sync_to_async
def _may_open(user, session, conversation_id):
    """`conversations.access` for a WebSocket: an adult who may use chats, and,
    for an open chat, may read that chat on this login."""
    from . import access
    from .models import Conversation

    if not access.can_chat(user):
        return False
    if conversation_id is None:
        return True
    conversation = Conversation.objects.select_related("dojo").filter(pk=conversation_id).first()
    return conversation is not None and access.can_read_for_session(user, session, conversation)


def render_change(user, session, language: str, open_id: int | None, event: dict) -> str:
    """The fragments for one change, or "" when `user` may not see it."""
    from . import access, services
    from .models import Conversation, Message
    from .queries import bubbles, chat_list

    conversation = Conversation.objects.select_related("dojo", "family").filter(pk=event["conversation"]).first()
    if conversation is None or not access.can_read_for_session(user, session, conversation):
        return ""
    side = access.side_in(user, conversation)
    parts = []
    with translation.override(language):
        rows = chat_list(user)
        for row in [row for section in rows.values() for row in section]:
            if row.conversation.pk == conversation.pk:
                parts.append(
                    render_to_string(
                        "conversations/partials/_list_row.html",
                        {"row": row, "open_id": open_id, "oob": True},
                    )
                )
        if open_id == conversation.pk:
            message = (
                Message.objects.select_related("reply_to", "about_ninja", "about_event")
                .filter(pk=event["message"])
                .first()
            )
            if message is not None and not (event.get("new") and message.author_id == user.pk):
                bubble = bubbles(conversation, [message], user, side)[0]
                html = render_to_string(
                    "conversations/partials/_message.html",
                    {"bubble": bubble, "conversation": conversation, "side": side, "oob": not event.get("new")},
                )
                if event.get("new"):
                    parts.append(f'<div hx-swap-oob="beforeend:#chat-log">{html}</div>')
                    services.mark_read(conversation, user, side)
                else:
                    parts.append(html)
    return "".join(parts)


class ChatConsumer(AsyncWebsocketConsumer):
    """Backs ws://.../ws/chat/ and ws://.../ws/chat/<conversation_id>/ (see
    routing.py): one connection per open chat app."""

    async def connect(self):
        user = self.scope["user"]
        self.open_id = self.scope.get("url_route", {}).get("kwargs", {}).get("conversation_id")

        if not user.is_authenticated or not await _may_open(user, self.scope.get("session") or {}, self.open_id):
            await self.close()
            return

        self.group_name = f"chat_user_{user.pk}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def chat_change(self, event):
        """Handles a `{"type": "chat.change"}` group-send from
        conversations.services (Channels dispatches a group event's `type`,
        dots converted to underscores, to the same-named method)."""
        html = await database_sync_to_async(render_change)(
            self.scope["user"], self.scope.get("session") or {}, _language(self.scope), self.open_id, event
        )
        if html:
            await self.send(text_data=html)
