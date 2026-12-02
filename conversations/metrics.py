"""What the chat reports to /metrics/ (monitoring, CAPACITY.md): its gauges,
registered from ConversationsConfig.ready() so monitoring imports nothing of
it, and the event names it counts with `monitoring.recorder.count_event`:

- `chat_reply` (conversations.replies): `posted`, or why a reply by email
  wasn't (`REPLY_OUTCOMES`);
- `chat_push` (conversations.push), per device: `sent`, `gone` (404/410,
  the device forgotten), `refused` (another answer) or `error` (no
  answer)."""

from monitoring.recorder import count_event

from .models import Delivery, PushSubscription

REPLY = "chat_reply"
PUSH = "chat_push"


def figures() -> dict[str, int]:
    return {
        "push_devices": PushSubscription.objects.count(),
        "deliveries_pending": Delivery.objects.filter(outcome=Delivery.PENDING).count(),
    }


def count_reply(outcome: str) -> None:
    count_event(REPLY, outcome)


def count_push(outcome: str) -> None:
    count_event(PUSH, outcome)
