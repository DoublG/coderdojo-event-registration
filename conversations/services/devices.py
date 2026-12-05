"""Phones and browsers that get push notifications (`conversations.push` sends them)."""

from django.db import transaction
from django.utils.translation import gettext as _

from accounts.models import User

from .. import access, push
from ..models import PushSubscription
from .base import ConversationError

MAX_DEVICES = 10


def device_label(user_agent: str) -> str:
    """ "Firefox on Android" from a browser's User-Agent, for the devices list."""
    agent = user_agent or ""
    browser = next(
        (
            name
            for marker, name in (
                ("Edg/", "Edge"),
                ("OPR/", "Opera"),
                ("SamsungBrowser", "Samsung Internet"),
                ("Firefox/", "Firefox"),
                ("FxiOS", "Firefox"),
                ("CriOS", "Chrome"),
                ("Chrome/", "Chrome"),
                ("Safari/", "Safari"),
            )
            if marker in agent
        ),
        "",
    )
    system = next(
        (
            name
            for marker, name in (
                ("Android", "Android"),
                ("iPhone", "iPhone"),
                ("iPad", "iPad"),
                ("Windows", "Windows"),
                ("Mac OS X", "macOS"),
                ("CrOS", "ChromeOS"),
                ("Linux", "Linux"),
            )
            if marker in agent
        ),
        "",
    )
    if browser and system:
        return _("%(browser)s on %(system)s") % {"browser": browser, "system": system}
    return browser or system or _("A browser")


def endpoint_hash(endpoint: str) -> str:
    import hashlib

    return hashlib.sha256(endpoint.encode()).hexdigest()


def _valid_key(value: str, length: int) -> bool:
    import base64
    import binascii

    try:
        return len(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))) == length
    except (binascii.Error, ValueError):
        return False


def add_device(user: User, endpoint: str, p256dh: str, auth: str, user_agent: str = "") -> PushSubscription:
    """This browser turned notifications on: remember its push address and
    keys (one row per address, so a browser that changes accounts moves
    with it). At most `MAX_DEVICES` per account: the oldest goes."""
    if not access.can_chat(user):
        raise ConversationError(_("Notifications are for the chat's users."))
    if len(endpoint) > 1000 or not push.is_push_service(endpoint):
        raise ConversationError(_("This browser's push address isn't one we can use."))
    if not (_valid_key(p256dh, 65) and _valid_key(auth, 16)):
        raise ConversationError(_("This browser's push keys aren't ones we can use."))
    with transaction.atomic():
        subscription, _created = PushSubscription.objects.update_or_create(
            endpoint_hash=endpoint_hash(endpoint),
            defaults={
                "endpoint": endpoint,
                "user": user,
                "p256dh": p256dh,
                "auth": auth,
                "device_label": device_label(user_agent)[:100],
                "failures": 0,
            },
        )
        stale = list(user.push_subscriptions.order_by("-created_at", "-pk").values_list("pk", flat=True)[MAX_DEVICES:])
        PushSubscription.objects.filter(pk__in=stale).delete()
    return subscription


def remove_device(user: User, *, pk: int | None = None, endpoint: str = "") -> int:
    """Forget one of `user`'s devices (by id, or by the browser's push
    address when it turns notifications off itself); how many went."""
    devices = user.push_subscriptions.all()
    if pk is not None:
        devices = devices.filter(pk=pk)
    elif endpoint:
        devices = devices.filter(endpoint_hash=endpoint_hash(endpoint))
    else:
        return 0
    removed, _rows = devices.delete()
    return removed
