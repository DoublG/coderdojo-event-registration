"""Showing a chat message's text (DATA_MODEL_MESSAGES.md §32, decision 11):
escaped, line breaks kept, the people it mentions (and @channel) marked,
and links made clickable:

- in a team chat every http(s) link opens in a new tab, and `*bold*`,
  `_italic_` and `` `code` `` are shown as such;
- in a chat with a family only the site's own pages are links; any other
  link goes through "You're leaving the site" first
  (`conversations.views.chat_leaving`), so a phishing link can't pose as the
  dojo.

The message's own text never brings markup of its own: everything is
escaped first, then only these tags are added."""

import re
from urllib.parse import quote

from django import template
from django.conf import settings
from django.template.defaultfilters import linebreaksbr
from django.urls import reverse
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()

URL_RE = re.compile(r"(https?://[^\s<>\"']+)")
_TRAILING = ".,;:!?)]}'\""
_FORMATS = (
    (re.compile(r"`([^`\n]+)`"), r"<code>\1</code>"),
    (re.compile(r"(?<![\w*])\*(\S(?:[^*\n]*?\S)?)\*(?![\w*])"), r"<strong>\1</strong>"),
    (re.compile(r"(?<![\w_])_(\S(?:[^_\n]*?\S)?)_(?![\w_])"), r"<em>\1</em>"),
)


def is_own_url(url: str) -> bool:
    return url == settings.SITE_URL or url.startswith(settings.SITE_URL + "/")


def _text(segment: str, names: list[str], formatting: bool) -> str:
    text = escape(segment)
    if formatting:
        for pattern, replacement in _FORMATS:
            text = pattern.sub(replacement, text)
    for name in names:
        pattern = re.compile("@" + re.escape(escape(name)), re.IGNORECASE)
        text = pattern.sub(lambda match: f'<span class="cd-chat__mention">{match.group(0)}</span>', text)
    return text


def _link(url: str, team_chat: bool) -> str:
    trail = ""
    while url and url[-1] in _TRAILING:
        trail = url[-1] + trail
        url = url[:-1]
    shown = escape(url)
    if is_own_url(url):
        html = f'<a href="{shown}">{shown}</a>'
    elif team_chat:
        html = f'<a href="{shown}" target="_blank" rel="noopener noreferrer nofollow">{shown}</a>'
    else:
        leaving = reverse("chat_leaving") + "?to=" + quote(url, safe="")
        html = f'<a href="{escape(leaving)}" rel="nofollow">{shown}</a>'
    return html + escape(trail)


@register.filter
def chat_body(bubble):
    names = sorted(set(bubble.mention_names), key=len, reverse=True)
    if bubble.team_chat:
        names.append("channel")
    parts = []
    for index, segment in enumerate(URL_RE.split(bubble.message.body)):
        # split() with a group: odd indexes are the links.
        parts.append(_link(segment, bubble.team_chat) if index % 2 else _text(segment, names, bubble.team_chat))
    return mark_safe(linebreaksbr("".join(parts), autoescape=False))  # noqa: S308 - escaped, only our tags added
