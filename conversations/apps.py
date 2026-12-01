from django.apps import AppConfig


class ConversationsConfig(AppConfig):
    """Chat between a dojo and its families, and within its team
    (DATA_MODEL_MESSAGES.md, §32)."""

    name = "conversations"

    def ready(self) -> None:
        from . import signals

        signals.connect()
