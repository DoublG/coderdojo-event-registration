"""Where a family's answer to a mail goes: a chat app registers a function
here from its AppConfig.ready() (conversations, DATA_MODEL_MESSAGES.md §32,
decision 17), so the mail engine imports none of it (CODING_STANDARDS.md,
"Layers"). `send()` asks for a mail with a dojo; the first non-empty
address wins over the `reply_to` the caller passed (a dojo's own address)."""

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from accounts.models import User
    from dojos.models import Dojo

ReplyAddress = Callable[["User", str, "Dojo"], str]

_FUNCTIONS: list[ReplyAddress] = []


def register(function: ReplyAddress) -> None:
    """`function(user, category, dojo)` → a reply address, or ""."""
    if function not in _FUNCTIONS:
        _FUNCTIONS.append(function)


def address_for(user: "User", category: str, dojo: "Dojo") -> str:
    for function in _FUNCTIONS:
        if address := function(user, category, dojo):
            return address
    return ""
