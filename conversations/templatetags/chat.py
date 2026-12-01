"""Showing a chat message's text: escaped, line breaks kept, the people it
mentions (and @channel) highlighted. Never a link made clickable, never any
markup from the message itself (DATA_MODEL_MESSAGES.md §32, decision 11)."""

import re

from django import template
from django.template.defaultfilters import linebreaksbr
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def chat_body(bubble):
    text = escape(bubble.message.body)
    names = sorted(set(bubble.mention_names), key=len, reverse=True)
    if bubble.team_chat:
        names.append("channel")
    for name in names:
        pattern = re.compile("@" + re.escape(escape(name)), re.IGNORECASE)
        text = pattern.sub(lambda match: f'<span class="cd-chat__mention">{match.group(0)}</span>', text)
    return mark_safe(linebreaksbr(text, autoescape=False))  # noqa: S308 - escaped above, only our spans added
