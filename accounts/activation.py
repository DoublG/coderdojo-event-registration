"""Confirming the email address before an account is active (DATA_MODEL.md §33).

A public sign-up (accounts.views.register_guardian, register_individual)
makes the account inactive and `awaiting_confirmation`, as
django-registration's activation workflow does, and mails a link to the
address it gave. Until that link is opened the account can't log in, gets
no mail but its activation, and holds the address only loosely: signing up
again with the same address replaces it, so typing someone else's address
locks nobody out of their own. The nightly retention job deletes an account
that was never confirmed `UNCONFIRMED_DAYS` after sign-up.

- An account on a password gets the `account_activation` mail. The link
  opens a page that asks (GET never activates: mail scanners follow
  links), and its button activates the account (`activate`); then the
  person logs in on /login/, the only way in (no second door).
- An account on a login link gets its first login link
  (accounts.login_links), as before: opening it activates the account and
  logs in, through the same login steps.

Asking again: logging in with the right password, asking for a password
reset or for a login link all mail a new link to an account that's still
waiting (`send_activation`, one a minute per account). The token is in
the style of Django's password reset, over the account's password hash,
address and state, so it works once and only for this account as it was
made; it lasts `VALID_DAYS`.

Accounts made from an invitation (accounts.people.organisation_invitation_
sign_up) are active at once: the invitation came to that address. Accounts
made by the site itself (seeders, a guardian's login for a child) never
go through this.
"""

import logging
from datetime import timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

from mailing.categories import MailCategory
from mailing.services import send_or_log

from .login_links import FIRST_LINK_VALID_DAYS, _TimedTokens, send_login_link
from .models import Guardianship, Ninja, User

if TYPE_CHECKING:
    from datetime import datetime

    from django.db.models import QuerySet

logger = logging.getLogger(__name__)

# As long as the first login link (django-allauth's default is 3 days too).
VALID_DAYS = FIRST_LINK_VALID_DAYS
# An account never confirmed is deleted this long after sign-up (the
# `account` retention rule).
UNCONFIRMED_DAYS = 7
# One activation mail a minute per account.
RESEND_INTERVAL_SECONDS = 60


class ActivationTokens(_TimedTokens):
    """Over the password hash, the address and the state: it stops working
    once the account is active, or when the account was replaced."""

    key_salt = "accounts.activation.ActivationTokens"
    valid_seconds = VALID_DAYS * 24 * 3600

    def _make_hash_value(self, user: User, timestamp: int) -> str:
        email = (user.email or "").strip().lower()
        return f"{user.pk}{user.password}{timestamp}{email}{user.is_active}{user.awaiting_confirmation}"


tokens = ActivationTokens()


def pending() -> "QuerySet[User]":
    """Accounts still waiting for their address to be confirmed."""
    return User.objects.filter(awaiting_confirmation=True, is_active=False)


def make_pending(user: User) -> None:
    """Mark a new account (not saved yet) as waiting for its confirmation."""
    user.is_active = False
    user.awaiting_confirmation = True


def activation_url(user: User, next_url: str | None = None) -> str:
    path = reverse(
        "account_activate",
        kwargs={"uidb64": urlsafe_base64_encode(force_bytes(user.pk)), "token": tokens.make_token(user)},
    )
    return settings.SITE_URL + path + (f"?{urlencode({'next': next_url})}" if next_url else "")


def user_from_link(uidb64: str, token: str) -> User | None:
    """The account an activation link is for, while it's still waiting;
    None when the link is broken, expired, or already used."""
    try:
        pk = int(force_str(urlsafe_base64_decode(uidb64)))
    except (TypeError, ValueError, OverflowError):
        return None
    user = pending().filter(pk=pk).first()
    if user is None or not tokens.check_token(user, token):
        return None
    return user


def send_activation(user: User, next_url: str | None = None, throttle: bool = False) -> bool:
    """Mail `user` the link that confirms its address: the first login link
    for an account on a login link, the `account_activation` mail
    otherwise. With `throttle`, at most one a minute per account (asked
    again from the login, password-reset or login-link pages); False when
    nothing was sent for that reason."""
    if throttle and cache.add(f"accounts:activation:{user.pk}", 1, RESEND_INTERVAL_SECONDS) is False:
        return False
    if user.uses_login_link:
        send_login_link(user, next_url=next_url, first=True)
    else:
        send_or_log(
            user,
            MailCategory.SERVICE,
            "account_activation",
            {"activation_url": activation_url(user, next_url), "valid_days": VALID_DAYS},
        )
    return True


def activate(user: User) -> User:
    """Confirm the address: the account is active from now on. Checked
    again under a lock, so two clicks activate once."""
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        if user.awaiting_confirmation:
            user.is_active = True
            user.awaiting_confirmation = False
            user.save(update_fields=["is_active", "awaiting_confirmation"])
    return user


def discard(user: User) -> None:
    """Delete an account that was never confirmed, with the children it
    added at sign-up (nobody else is their guardian: an account can't log in
    before it's confirmed, so it can't have been given another child)."""
    with transaction.atomic():
        children = Ninja.objects.of_guardian(user).exclude(
            pk__in=Guardianship.objects.exclude(guardian=user).values("ninja")
        )
        for child in children:
            child.delete()
        user.delete()


def discard_pending_with(email: str) -> int:
    """Signing up again with an address: an earlier sign-up with it that was
    never confirmed goes (whoever opens the new link gets the new account)."""
    count = 0
    for user in pending().filter(email__iexact=email):
        discard(user)
        count += 1
    return count


def remove_unconfirmed(now: "datetime | None" = None) -> int:
    """The `account` retention rule for an account never confirmed:
    deleted `UNCONFIRMED_DAYS` after sign-up."""
    cutoff = (now or timezone.now()) - timedelta(days=UNCONFIRMED_DAYS)
    count = 0
    for user in pending().filter(date_joined__lt=cutoff):
        try:
            discard(user)
        except Exception:
            logger.exception("activation: removing unconfirmed account %s failed", user.pk)
            continue
        count += 1
    return count
