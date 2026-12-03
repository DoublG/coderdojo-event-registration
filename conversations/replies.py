"""Answers by email (DATA_MODEL_MESSAGES.md §32, decision 17, "Replies by
email: how it runs"). Every chat mail, and every mail shown as a tile in a
family's dojo chat, has its own Reply-To (`reply_tokens`). The beat job
`conversations.tasks.process_replies` (every 2 minutes) runs
`ReplyProcessor().process()` over the replies mailbox, read with the bounce
mailbox's readers (`mailing.bounce`, IMAP or POP3) and its log of handled
mail (`ProcessedImapMessage`, under its own name), so no mail is posted
twice. Each mail is posted only when:

- it isn't an auto-reply (out of office, a list);
- it was sent to a reply address of ours with a valid token;
- its From is the token's account's current address, and our mail server
  saw it pass DMARC, or SPF and DKIM (`Authentication-Results`, unless
  MESSAGES_REPLY_REQUIRE_AUTHENTICATION is off: the devcontainer only);
- or, for a visitor chat's address ("v"), its From is the chat's visitor
  address (and it passed the same check), the team didn't block it, and the
  visitor's text lands in that chat (`visitors.write_from_visitor`);
- the account may still write there: a family to its dojo (a tile mail's
  answer, or an answer to a group's announcement, lands in its dojo chat,
  never in the group), a team member to a family's dojo chat or a team chat
  it's in, but not when its role asks for more than a password at login
  (open point 7: the mailbox would be a way round two-step login).

The text is the reply without its quote and signature (`quotes`), at most
`services.MAX_LENGTH` characters; attached files aren't kept, the message
says how many. The raw mail isn't kept either. A mail that isn't posted is
only logged, with its reason: the site never answers a reply by mail."""

import logging
import re
from collections.abc import Iterator
from email.message import EmailMessage as Mail
from email.utils import getaddresses, parseaddr

from django.conf import settings
from django.db import transaction

from accounts.models import User
from accounts.sign_in import PASSWORD, requirements_for
from dojos.models import Dojo
from mailing.bounce import MAILBOX_CLASSES, Mailbox, MailboxConfig, Uid
from mailing.models import EmailMessage, ProcessedImapMessage

from . import access, metrics, reply_tokens, services
from .models import Conversation, Message, Side
from .queries import TILE_CATEGORIES
from .quotes import attachment_count, reply_text

logger = logging.getLogger(__name__)

# Where an address a reply was sent to can be found.
RECIPIENT_HEADERS = ("Delivered-To", "X-Original-To", "Envelope-To", "To", "Cc")
POSTED = "posted"


def reply_mailbox() -> MailboxConfig:
    return MailboxConfig(
        host=settings.MESSAGES_REPLY_IMAP_HOST,
        port=settings.MESSAGES_REPLY_IMAP_PORT,
        ssl=settings.MESSAGES_REPLY_IMAP_SSL,
        user=settings.MESSAGES_REPLY_IMAP_USER,
        password=settings.MESSAGES_REPLY_IMAP_PASSWORD,
        folder=settings.MESSAGES_REPLY_IMAP_MAILBOX,
        name="replies",
    )


def is_on() -> bool:
    return reply_tokens.enabled() and bool(settings.MESSAGES_REPLY_IMAP_HOST)


# Why a reply wasn't posted, as counted on /metrics/ (conversations.metrics,
# `coderdojo_events_total{event="chat_reply"}`); the log has the details.
AUTO_REPLY = "auto_reply"
NO_REPLY_ADDRESS = "no_reply_address"
NO_ACCOUNT = "no_account"
WRONG_SENDER = "wrong_sender"
NOT_AUTHENTICATED = "not_authenticated"
NO_ACCESS = "no_access"
SIGN_IN_POLICY = "sign_in_policy"
REFUSED = "refused"  # the chat's own rules (services.ConversationError)
EMPTY = "empty"  # nothing left once the quote was cut


class ReplyError(Exception):
    """Why a reply isn't posted (logged, never shown to anyone): `code`
    for /metrics/, the message for the log."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class ReplyProcessor:
    def __init__(self, mailbox_class: type[Mailbox] | None = None) -> None:
        self.mailbox_class = mailbox_class or MAILBOX_CLASSES[settings.MESSAGES_REPLY_PROTOCOL]

    def process(self) -> int:
        """Posts the new replies; how many were posted."""
        posted = 0
        with self.mailbox_class(reply_mailbox()) as mailbox:
            for uid, mail in self.get_new_messages(mailbox):
                with transaction.atomic():
                    _row, new = ProcessedImapMessage.objects.get_or_create(mailbox=mailbox.key, uid=str(uid))
                    if not new:
                        continue
                    outcome, detail = self.handle(mail)
                metrics.count_reply(outcome)
                if outcome == POSTED:
                    posted += 1
                else:
                    logger.info("conversations: reply %s in %s not posted: %s", uid, mailbox.key, detail)
        return posted

    def get_new_messages(self, mailbox: Mailbox) -> Iterator[tuple[Uid, Mail]]:
        for uid in mailbox.unprocessed_uids()[: settings.MESSAGES_REPLY_BATCH]:
            yield uid, mailbox.fetch(uid)

    def handle(self, mail: Mail) -> tuple[str, str]:
        """Posts `mail` in its chat: (POSTED or the reason's code, details
        for the log)."""
        try:
            message = self.post(mail)
        except ReplyError as error:
            return error.code, str(error)
        except services.ConversationError as error:
            return REFUSED, f"refused: {error}"
        return (POSTED, "") if message else (EMPTY, "no text once the quote was cut")

    def post(self, mail: Mail) -> Message | None:
        if is_auto_reply(mail):
            raise ReplyError(AUTO_REPLY, "an auto-reply")
        target = self.target(mail)
        if target.kind == reply_tokens.VISITOR:
            return self.post_as_visitor(mail, target)
        user = User.objects.filter(pk=target.user_id, is_active=True).first()
        if user is None:
            raise ReplyError(NO_ACCOUNT, "no such account")
        if not same_address(parseaddr(str(mail.get("From") or ""))[1], user.email):
            raise ReplyError(WRONG_SENDER, "sent from another address than the account's")
        if settings.MESSAGES_REPLY_REQUIRE_AUTHENTICATION and not passed_authentication(mail):
            raise ReplyError(NOT_AUTHENTICATED, "the sender wasn't authenticated")
        conversation, side = self.chat(target, user)
        text = reply_text(mail)[: services.MAX_LENGTH].strip()
        if not text:
            return None
        return services.post_email_reply(
            conversation,
            user,
            text,
            side=side,
            mail=answered_mail(mail, user),
            dropped=attachment_count(mail),
        )

    def post_as_visitor(self, mail: Mail, target: reply_tokens.ReplyTarget) -> Message | None:
        """A visitor answered the team's mail: into their visitor chat."""
        from .visitors import write_from_visitor

        conversation = (
            Conversation.objects.select_related("dojo")
            .filter(pk=target.target_id, kind=Conversation.VISITOR_CHAT)
            .first()
        )
        if conversation is None:
            raise ReplyError(NO_ACCESS, "no visitor chat to answer in")
        if not same_address(parseaddr(str(mail.get("From") or ""))[1], conversation.visitor_email or ""):
            raise ReplyError(WRONG_SENDER, "sent from another address than the visitor's")
        if settings.MESSAGES_REPLY_REQUIRE_AUTHENTICATION and not passed_authentication(mail):
            raise ReplyError(NOT_AUTHENTICATED, "the sender wasn't authenticated")
        if conversation.visitor_blocked_at is not None:
            raise ReplyError(NO_ACCESS, "the dojo blocked this address")
        text = reply_text(mail)[: services.MAX_LENGTH].strip()
        if not text:
            return None
        return write_from_visitor(
            conversation,
            text,
            by_email=True,
            mail=answered_visitor_mail(mail, conversation),
            dropped=attachment_count(mail),
        )

    def target(self, mail: Mail) -> reply_tokens.ReplyTarget:
        for header in RECIPIENT_HEADERS:
            for _name, address in getaddresses([str(value) for value in mail.get_all(header) or []]):
                if (target := reply_tokens.token_in(address)) is not None:
                    return target
        raise ReplyError(NO_REPLY_ADDRESS, "no valid reply address")

    def chat(self, target: reply_tokens.ReplyTarget, user: User) -> tuple[Conversation, str]:
        """The chat the reply goes to, and `user`'s side in it."""
        if target.kind == reply_tokens.DOJO:
            dojo = Dojo.objects.filter(pk=target.target_id).first()
            if dojo is None or not access.can_open_with(user, dojo):
                raise ReplyError(NO_ACCESS, "the family can't write to this dojo")
            conversation = services.dojo_chat(dojo, user)
        else:
            found = Conversation.objects.select_related("dojo", "family").filter(pk=target.target_id).first()
            if found is None or found.is_group:
                raise ReplyError(NO_ACCESS, "no chat to answer in")
            conversation = found
        side = access.side_in(user, conversation)
        if side is None:
            raise ReplyError(NO_ACCESS, "the account can't read this chat any more")
        if side == Side.TEAM and requirements_for(user)[0].level != PASSWORD:
            raise ReplyError(SIGN_IN_POLICY, "the account's role asks for more than a password at login")
        return conversation, side


def reply_address_for_mail(user: User, category: str, dojo: Dojo) -> str:
    """The Reply-To of a mail about `dojo` (`mailing.reply_addresses`, which
    `send()` asks): a tile mail's answer goes to the family's dojo chat. ""
    for any other mail, an organisation dojo, or while the feature is off."""
    if category not in TILE_CATEGORIES or not reply_tokens.enabled() or not access.can_chat(user):
        return ""
    if dojo.kind == Dojo.ORGANISATION:
        return ""
    return reply_tokens.address(reply_tokens.DOJO, dojo.pk, user.pk)


def reply_address_for_chat(user: User, conversation: Conversation) -> str:
    """The Reply-To of a mail about new messages in `conversation`: a family
    answers in its dojo chat (also for a group's announcement), a team member
    in the chat itself."""
    if not reply_tokens.enabled():
        return ""
    if conversation.is_group or (conversation.kind == Conversation.DOJO_CHAT and conversation.family_id == user.pk):
        if conversation.is_group and access.is_team(user, conversation.dojo):
            return ""
        return reply_tokens.address(reply_tokens.DOJO, conversation.dojo_id, user.pk)
    return reply_tokens.address(reply_tokens.CONVERSATION, conversation.pk, user.pk)


def is_auto_reply(mail: Mail) -> bool:
    auto = str(mail.get("Auto-Submitted") or "no").strip().lower()
    precedence = str(mail.get("Precedence") or "").strip().lower()
    return (
        auto != "no"
        or precedence in ("bulk", "junk", "list", "auto_reply")
        or any(mail.get(name) for name in ("X-Autoreply", "X-Autorespond", "List-Id"))
    )


def same_address(sender: str, account: str) -> bool:
    return bool(sender) and sender.strip().lower() == (account or "").strip().lower()


_RESULT = re.compile(r"\b(dmarc|spf|dkim)\s*=\s*([a-z]+)", re.IGNORECASE)


def passed_authentication(mail: Mail) -> bool:
    """Our mail server's verdict (RFC 8601): DMARC passed, or both SPF and
    DKIM did. Only the header of MESSAGES_REPLY_AUTHSERV_ID counts (or the
    topmost one, which the receiving server adds last): anything below it
    may come from the sender."""
    headers = [str(value) for value in mail.get_all("Authentication-Results") or []]
    authserv = settings.MESSAGES_REPLY_AUTHSERV_ID.strip().lower()
    if authserv:
        headers = [value for value in headers if value.strip().lower().split(";", 1)[0].strip() == authserv]
    if not headers:
        return False
    results: dict[str, str] = {}
    for method, result in _RESULT.findall(headers[0]):
        results.setdefault(method.lower(), result.lower())
    return results.get("dmarc") == "pass" or (results.get("spf") == "pass" and results.get("dkim") == "pass")


def answered_mail(mail: Mail, user: User) -> EmailMessage | None:
    """The mail of ours `user` answered, from In-Reply-To and References."""
    ids = re.findall(r"<[^<>\s]+>", f"{mail.get('In-Reply-To') or ''} {mail.get('References') or ''}")
    if not ids:
        return None
    return (
        EmailMessage.objects.select_related(None)
        .filter(user=user, message_id__in=ids)
        .only("pk", "subject", "user_id")
        .order_by("-created_at")
        .first()
    )


def answered_visitor_mail(mail: Mail, conversation: Conversation) -> EmailMessage | None:
    """The mail of ours the visitor answered, from In-Reply-To and References."""
    ids = re.findall(r"<[^<>\s]+>", f"{mail.get('In-Reply-To') or ''} {mail.get('References') or ''}")
    if not ids or not conversation.visitor_email:
        return None
    return (
        EmailMessage.objects.filter(
            user__isnull=True, recipient__iexact=conversation.visitor_email, message_id__in=ids
        )
        .order_by("-pk")
        .first()
    )
