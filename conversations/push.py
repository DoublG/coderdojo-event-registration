"""Push on phones (DATA_MODEL_MESSAGES.md §32, decision 15; phase 6).

A device that turned notifications on (the chat's settings, `bundle.js`'s
`CoderDojo.initPush`) gave us a `PushSubscription`: its push service's
address and keys. For a new message, `push_message` (a task on the default
queue, queued when the message is sent) sends every recipient's devices a
short notification: the chat's title and the start of the message (open
point 3), never more. Each one is encrypted for its device (RFC 8291,
`http_ece`) and signed with our VAPID key (RFC 8292, `py_vapid`), so the
push service can neither read it nor pretend to be us.

A push that reached a device marks the recipient's `Delivery.pushed_at`;
the mail job then sends no mail about it (mail is the fallback for whoever
has no push), and the team sees "Pushed at 10:51". A muted chat pushes
nothing (an @mention still does), like its mail. A device the push service
says is gone (404, 410) is removed, and so is one that failed
`PushSubscription.FAILURE_LIMIT` times in a row.

The push address comes from the browser, so it is only used when it's on a
known push service (`is_push_service`, `settings.WEB_PUSH_SERVICE_HOSTS`):
checked when a device is added and again before every push, and redirects
are never followed. Otherwise an account could make our worker POST to any
address, our own network included (server-side request forgery)."""

import base64
import json
import logging
import time
from functools import cache
from urllib.parse import urlparse

import http_ece
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from py_vapid import Vapid02

from accounts.models import User

from . import metrics
from .models import Delivery, Message, Participant, PushSubscription, Side

logger = logging.getLogger(__name__)

TIMEOUT = 10  # seconds per push service request
TTL = 24 * 3600  # how long a push service keeps a push for a device that's off
PREVIEW = 120  # characters of the message in a notification


def is_on() -> bool:
    return bool(settings.WEB_PUSH_VAPID_PRIVATE_KEY)


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


@cache
def _vapid(private_key: str) -> Vapid02:
    return Vapid02.from_raw(private_key.encode())


def public_key(private_key: str = "") -> str:
    """Our VAPID public key (or `private_key`'s), for the browser's
    `applicationServerKey` (base64url, uncompressed point); "" while push is
    off."""
    private_key = private_key or settings.WEB_PUSH_VAPID_PRIVATE_KEY
    if not private_key:
        return ""
    key = _vapid(private_key).public_key
    return _b64encode(key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


def new_private_key() -> str:
    """A new VAPID private key, raw and base64url (`manage.py vapid_keys`)."""
    key = ec.generate_private_key(ec.SECP256R1())
    return _b64encode(key.private_numbers().private_value.to_bytes(32, "big"))


def is_push_service(endpoint: str) -> bool:
    """Whether `endpoint` is an https address on one of the push services
    in `settings.WEB_PUSH_SERVICE_HOSTS`, on the standard port and without a
    user name or password in it."""
    try:
        parts = urlparse(endpoint)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme != "https" or port not in (None, 443) or parts.username or parts.password or not host:
        return False
    return any(
        host.endswith(allowed) if allowed.startswith(".") else host == allowed
        for allowed in (name.lower() for name in settings.WEB_PUSH_SERVICE_HOSTS)
    )


def encrypt(subscription: PushSubscription, payload: bytes) -> bytes:
    """`payload` encrypted for `subscription`'s device (aes128gcm)."""
    return http_ece.encrypt(
        payload,
        private_key=ec.generate_private_key(ec.SECP256R1()),
        dh=_b64decode(subscription.p256dh),
        auth_secret=_b64decode(subscription.auth),
        version="aes128gcm",
    )


def _headers(endpoint: str) -> dict[str, str]:
    parts = urlparse(endpoint)
    claims = {
        "aud": f"{parts.scheme}://{parts.netloc}",
        "sub": settings.WEB_PUSH_CONTACT,
        "exp": int(time.time()) + 12 * 3600,
    }
    return {
        **_vapid(settings.WEB_PUSH_VAPID_PRIVATE_KEY).sign(claims),
        "TTL": str(TTL),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "Urgency": "normal",
    }


def send(subscription: PushSubscription, payload: dict[str, str]) -> bool:
    """Push `payload` (JSON for the service worker) to one device; whether
    the push service took it. Forgets a device that's gone, or whose
    address isn't on a known push service (one saved before that check)."""
    if not is_push_service(subscription.endpoint):
        logger.warning("conversations: subscription %s is not on a known push service, removed", subscription.pk)
        metrics.count_push("not_push_service")
        subscription.delete()
        return False
    body = encrypt(subscription, json.dumps(payload).encode())
    try:
        response = requests.post(
            subscription.endpoint,
            data=body,
            headers=_headers(subscription.endpoint),
            timeout=TIMEOUT,
            allow_redirects=False,
        )
    except requests.RequestException as error:
        logger.info("conversations: push to subscription %s failed: %s", subscription.pk, error)
        metrics.count_push("error")
        _failed(subscription)
        return False
    if response.status_code in (404, 410):
        metrics.count_push("gone")
        subscription.delete()
        return False
    if not 200 <= response.status_code < 300:
        logger.info("conversations: push to subscription %s refused: %s", subscription.pk, response.status_code)
        metrics.count_push("refused")
        _failed(subscription)
        return False
    metrics.count_push("sent")
    PushSubscription.objects.filter(pk=subscription.pk).update(last_used_at=timezone.now(), failures=0)
    return True


def _failed(subscription: PushSubscription) -> None:
    PushSubscription.objects.filter(pk=subscription.pk).update(failures=F("failures") + 1)
    PushSubscription.objects.filter(pk=subscription.pk, failures__gte=PushSubscription.FAILURE_LIMIT).delete()


def payload_for(message: Message, user: User) -> dict[str, str]:
    """What the notification shows `user`: the chat's title and who wrote
    what, cut short; tapping it opens the chat."""
    from django.urls import reverse

    from .announce import _title_for

    conversation = message.conversation
    text = message.body if len(message.body) <= PREVIEW else message.body[: PREVIEW - 1].rstrip() + "…"
    return {
        "title": _title_for(conversation, user),
        # The team's messages say who on the team wrote; a family's chat is
        # already named after the family.
        "body": f"{message.author_name}: {text}" if message.side == Side.TEAM else text,
        "url": reverse("chat_conversation", args=[conversation.pk]),
        "tag": f"chat-{conversation.pk}",
    }


def push_message(message_id: int) -> int:
    """Push a new message to its recipients' devices; how many recipients
    were reached."""
    if not is_on():
        return 0
    message = (
        Message.objects.select_related("conversation__dojo", "conversation__family")
        .filter(pk=message_id, deleted_at__isnull=True)
        .first()
    )
    if message is None:
        return 0
    deliveries = list(
        Delivery.objects.filter(
            message=message, outcome=Delivery.PENDING, pushed_at__isnull=True, user__isnull=False
        ).select_related("user")
    )
    if not deliveries:
        return 0
    users = [d.user_id for d in deliveries if d.user_id is not None]
    devices: dict[int, list[PushSubscription]] = {}
    for subscription in PushSubscription.objects.filter(user_id__in=users):
        devices.setdefault(subscription.user_id, []).append(subscription)
    muted = _muted(message, users)
    reached = 0
    for delivery in deliveries:
        if delivery.user is None or delivery.user_id in muted or delivery.user_id not in devices:
            continue
        payload = payload_for(message, delivery.user)
        if any([send(subscription, payload) for subscription in devices[delivery.user_id]]):
            with transaction.atomic():
                Delivery.objects.filter(pk=delivery.pk, pushed_at__isnull=True).update(pushed_at=timezone.now())
            reached += 1
    return reached


def _muted(message: Message, users: list[int]) -> set[int]:
    """Who muted the chat now (an @mention of them still pushes)."""
    from .models import Mention

    now = timezone.now()
    muted = set(
        Participant.objects.filter(
            conversation_id=message.conversation_id, user_id__in=users, muted_until__gt=now
        ).values_list("user_id", flat=True)
    )
    mentioned = set(Mention.objects.filter(message=message).values_list("user_id", flat=True))
    return muted - mentioned


def queue(message: Message, recipients: list[int]) -> None:
    """After the message is saved: push it from the default queue, when any
    recipient has a device (never a broker call for nobody)."""
    if not is_on() or not PushSubscription.objects.filter(user_id__in=recipients).exists():
        return

    def enqueue() -> None:
        from .tasks import push_new_message

        try:
            push_new_message.delay(message.pk)
        except Exception:
            # No broker: the mail job still tells them after the delay.
            logger.exception("conversations: couldn't queue the push for message %s", message.pk)

    transaction.on_commit(enqueue)


def test_push(user: User) -> int:
    """A test notification to every device of `user` (the settings page);
    how many took it."""
    from django.utils.translation import gettext as _

    payload = {
        "title": "CoderDojo",
        "body": _("Notifications work on this device."),
        "url": "/chat/settings/",
        "tag": "chat-test",
    }
    return sum(send(subscription, payload) for subscription in list(user.push_subscriptions.all()))
