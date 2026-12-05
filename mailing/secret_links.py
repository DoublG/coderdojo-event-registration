"""Links in a mail that work on their own: a password reset, a login link,
an account's activation, an invitation, ... Whoever has one can act as the
person it was mailed to while it's valid, so a stored mail's text never shows
them to anyone else (`mask`): not in the organisation dashboard's mail log,
not in a data export. The Django admin, open only on a time-boxed grant
(`accounts.admin_access`), keeps the full text, and opening a mail that holds
one is recorded in the audit log (`mailing.admin.EmailMessageAdmin`).

Each app registers the URL names of its token links from its
`AppConfig.ready()` (`register`); a link is recognised by the route it
resolves to on our own site, not by the template variable that made it, so a
template edit can't get around it and mail already stored is covered too.
The token in a chat mail's `Reply-To` (`reply+token@…`) is hidden as well."""

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.urls import Resolver404, resolve
from django.utils.translation import gettext as _

_URL_NAMES: set[str] = set()
_URL = re.compile(r"https?://[^\s<>\"'()\[\]]+", re.IGNORECASE)
_TRAILING = ".,;:!?*_"
_REPLY_TOKEN = re.compile(r"(reply\+)[^@\s<>\"']+(@)", re.IGNORECASE)


def register(*url_names: str) -> None:
    """These routes' links work on their own: hide them from stored mail."""
    _URL_NAMES.update(url_names)


def url_names() -> frozenset[str]:
    return frozenset(_URL_NAMES)


def is_secret(url: str) -> bool:
    """Whether `url` is one of our own site's registered token links."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.netloc.lower() != urlsplit(settings.SITE_URL).netloc.lower():
        return False
    try:
        match = resolve(parts.path or "/")
    except Resolver404:
        return False
    return match.url_name in _URL_NAMES


def mask(text: str) -> str:
    """`text` with every token link replaced by a note that it's hidden,
    and the token of a `reply+token@` address shortened to `…`."""
    if not text:
        return text
    hidden = _("[link hidden]")

    def replace(found: re.Match[str]) -> str:
        url = found.group(0)
        stripped = url.rstrip(_TRAILING)
        return hidden + url[len(stripped) :] if is_secret(stripped) else url

    return _REPLY_TOKEN.sub(r"\1…\2", _URL.sub(replace, text))


def holds_secret(*texts: str) -> bool:
    """Whether any of `texts` holds a token link or a reply token."""
    return any(text and mask(text) != text for text in texts)
