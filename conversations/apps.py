from django.apps import AppConfig


class ConversationsConfig(AppConfig):
    """Chat between a dojo and its families, and within its team
    (DATA_MODEL_MESSAGES.md, §32)."""

    name = "conversations"

    def ready(self) -> None:
        from mailing import reply_addresses, secret_links
        from monitoring.collect import register_source

        from . import metrics, signals
        from .replies import reply_address_for_mail

        secret_links.register("chat_visitor_confirm", "chat_visitor_stop")

        signals.connect()
        # A tile mail's answer lands in the family's dojo chat (replies.py).
        reply_addresses.register(reply_address_for_mail)
        register_source("chat", metrics.figures)  # /metrics/' chat gauges
