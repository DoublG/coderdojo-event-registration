"""Live chat (DATA_MODEL_MESSAGES.md §32): /ws/chat/?open=<conversation id>.

One socket per open chat app, joined to the account's own group
(`chat_user_<id>`), which `conversations.services` tells about every change
in a chat the account reads. For each event the consumer checks again that
the account may read that chat, then pushes what changed as htmx
out-of-band fragments (`htmx-ext-ws` swaps them, no client-side code): the
chat's row in the list, and in the open chat a new bubble at the bottom or
a changed bubble in place. A new message pushed to the open chat counts as
read. The author's own new message isn't pushed back: the send already put
it on their page.

Rendered without a request, in the page's language (the language cookie),
so the bubbles' forms carry no CSRF token: the chat page sends it as an
htmx header for every request instead.
"""

from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.template.loader import render_to_string
from django.utils import translation


def _language(scope) -> str:
    cookie = (scope.get("cookies") or {}).get(settings.LANGUAGE_COOKIE_NAME, "")
    codes = {code for code, _name in settings.LANGUAGES}
    return cookie if cookie in codes else settings.LANGUAGE_CODE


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
        for row in [*rows["family"], *rows["team"]]:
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
    async def connect(self):
        from .access import can_chat

        user = self.scope["user"]
        if not can_chat(user):
            await self.close()
            return
        query = parse_qs((self.scope.get("query_string") or b"").decode())
        try:
            self.open_id = int(query.get("open", [""])[0])
        except ValueError:
            self.open_id = None
        self.group_name = f"chat_user_{user.pk}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        """The page sends nothing the server acts on (htmx-ext-ws sends a
        form's fields on `ws-send`, which the chat doesn't use)."""

    async def chat_change(self, event):
        html = await database_sync_to_async(render_change)(
            self.scope["user"], self.scope.get("session") or {}, _language(self.scope), self.open_id, event
        )
        if html:
            await self.send(text_data=html)
