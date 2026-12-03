"""The reply address of a chat mail (DATA_MODEL_MESSAGES.md §32, decision 17):
`settings.MESSAGES_REPLY_ADDRESS` with "{token}" filled in, so an answer by
email lands in the right chat (`conversations.replies`).

A token names who may answer and where, never in clear text a person could
read something from: "d" + the dojo (the family's dojo chat with it: a reply
to a tile mail or to a group's announcement lands there, never in the
group), "c" + a conversation (a team member answering a chat) or "v" + a
visitor chat (its visitor, who has no account: the account is 0), then the
account, then a signature. Ids are in base 36 and everything is lowercase,
since mail servers may change the case of an address; the signature is 64
bits of an HMAC over SECRET_KEY (salt `conversations.reply`), enough
against guessing, and the whole token stays far below the 64 characters a
mailbox name may have. It doesn't expire: a family can answer a year-old
reminder. Whoever sends it is checked again on arrival (`replies`)."""

import re
from dataclasses import dataclass

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac

SALT = "conversations.reply"
DOJO = "d"
CONVERSATION = "c"
VISITOR = "v"
TOKEN_RE = re.compile(r"^([dcv])([0-9a-z]+)-([0-9a-z]+)-([0-9a-f]{16})$")


@dataclass(frozen=True)
class ReplyTarget:
    kind: str  # DOJO, CONVERSATION or VISITOR
    target_id: int  # a Dojo's or a Conversation's id
    user_id: int


def _base36(number: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    text = ""
    while True:
        number, rest = divmod(number, 36)
        text = digits[rest] + text
        if not number:
            return text


def _signature(payload: str) -> str:
    return salted_hmac(SALT, payload, algorithm="sha256").hexdigest()[:16]


def make_token(kind: str, target_id: int, user_id: int) -> str:
    payload = f"{kind}{_base36(target_id)}-{_base36(user_id)}"
    return f"{payload}-{_signature(payload)}"


def read_token(token: str) -> ReplyTarget | None:
    """The target of a token, or None when it isn't one of ours."""
    match = TOKEN_RE.match(token.strip().lower())
    if match is None:
        return None
    kind, target, user, signature = match.groups()
    if not constant_time_compare(signature, _signature(f"{kind}{target}-{user}")):
        return None
    return ReplyTarget(kind=kind, target_id=int(target, 36), user_id=int(user, 36))


def enabled() -> bool:
    return "{token}" in settings.MESSAGES_REPLY_ADDRESS


def address(kind: str, target_id: int, user_id: int) -> str:
    """The Reply-To for `user_id` answering into `target_id`, or "" while the
    feature is off."""
    if not enabled():
        return ""
    return settings.MESSAGES_REPLY_ADDRESS.replace("{token}", make_token(kind, target_id, user_id))


def token_in(recipient: str) -> ReplyTarget | None:
    """The target in an address a reply was sent to (any case), or None."""
    if not enabled():
        return None
    prefix, suffix = (re.escape(part) for part in settings.MESSAGES_REPLY_ADDRESS.split("{token}", 1))
    match = re.search(prefix + r"([0-9A-Za-z-]+)" + suffix, recipient, re.IGNORECASE)
    return read_token(match.group(1)) if match else None
