import smtplib

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from conversations import replies
from conversations.testing import reply_mail
from mailing.models import EmailMessage


class Command(BaseCommand):
    help = (
        "Development only: answer a sent mail by email, as its recipient, into the test mail server "
        "(Mailpit), so process_replies posts it in the chat. With --process, post it right away instead "
        "of waiting for the next beat run."
    )

    def add_arguments(self, parser):
        parser.add_argument("message", type=int, help="EmailMessage id of a sent mail with a reply address")
        parser.add_argument("text", help="what the reply says")
        parser.add_argument("--process", action="store_true", help="run the reply processor straight after")

    def handle(self, *args, message, text, process=False, **options):
        if not settings.DEBUG:
            raise CommandError("simulate_reply only runs with DEBUG on (never against a real mail server).")
        if not replies.is_on():
            raise CommandError("Set MESSAGES_REPLY_ADDRESS and MESSAGES_REPLY_IMAP_HOST (the devcontainer does).")
        row = EmailMessage.objects.select_related("user").filter(pk=message).exclude(message_id="").first()
        if row is None or not row.reply_to or row.user is None:
            raise CommandError("No sent mail with that id and a reply address (send one first).")
        mail = reply_mail(
            row.user.email,
            row.reply_to,
            text,
            subject=f"Re: {row.subject}",
            in_reply_to=row.message_id,
            quote="\n".join(f"> {line}" for line in row.body.splitlines()[:10]),
        )
        with smtplib.SMTP(settings.EMAIL_HOST, int(settings.EMAIL_PORT), timeout=settings.EMAIL_TIMEOUT) as smtp:
            smtp.send_message(mail, from_addr=row.user.email, to_addrs=[row.reply_to])
        self.stdout.write(f"Answered mail #{row.pk} as {row.user.email} to {row.reply_to}.")
        if process:
            posted = replies.ReplyProcessor().process()
            self.stdout.write(self.style.SUCCESS(f"Posted {posted} reply(ies)."))
