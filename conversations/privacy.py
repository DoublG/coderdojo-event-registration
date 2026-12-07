"""Personal data in the chat's models (DATA_MODEL.md §16, `core.privacy_registry`;
DATA_MODEL_MESSAGES.md §32, decision 18).

A dojo chat is about its family: every message in it (the team's answers
too) is found through `conversation__family`, so the family's export holds
the whole chat and erasing the family empties it; the nightly retention job
then removes the empty chat. A team member's own link (author, reporter) is
someone else's for the family's export, and on their own erasure only that
link goes: the team name frozen in `author_name` stays (keep_visible).

A visitor chat is about its visitor, who has no account: found through the
chat's `visitor_email` (an export or erasure by that address), like a
visitor's message still waiting for its confirmation (`VisitorRequest`)."""

from core.privacy_registry import Category, LegalBasis, Subject, personal, register

from .models import (
    Attachment,
    ChatSettings,
    Conversation,
    Delivery,
    Mention,
    Message,
    Participant,
    Poll,
    PollOption,
    PollVote,
    PushSubscription,
    Reaction,
    SavedMessage,
    VisitorRequest,
)

_SEEN_BY = (
    "The family; the dojo's champion and mentors (a team chat: its members); the organisation, read-only, "
    "on its chat log and reported chats and in the Django admin, each opening recorded in the audit log"
)
_ORGANISATION = "; the organisation's chat log (read-only, each opening recorded in the audit log)"

register(
    Conversation,
    subjects={Subject.ACCOUNT: "family", Subject.EMAIL: "visitor_email"},
    purpose="A chat between a dojo's team and a family",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by=_SEEN_BY,
    fields={
        # A team channel's name and purpose are the team's words, which can name people.
        ("family", "reported_at", "report_reason", "title", "description"): personal(Category.IDENTITY),
        # A visitor chat's visitor (no account), and what they and the team did with it.
        ("visitor_name", "visitor_email", "visitor_blocked_at", "visitor_stopped_at"): personal(Category.IDENTITY),
        # Someone else (a team member or the family itself) who reported it, or made the channel.
        ("reported_by", "created_by"): personal(Category.IDENTITY, export=False),
    },
    not_personal=[
        "id",
        "dojo",
        "kind",
        "follows",
        "event",
        "include_waiting",
        "needs_answer",
        "created_at",
        "last_message_at",
        "visitor_language",
    ],
)

register(
    Message,
    # The family's in its dojo chat (the team's answers too), and its author's
    # wherever they wrote it (a team member's own messages in team chats). The
    # team's posts to Announcements and groups go to many families and aren't
    # about one: a family's export has its Delivery rows for them, not the text.
    subjects={Subject.ACCOUNT: ("conversation__family", "author"), Subject.EMAIL: "conversation__visitor_email"},
    purpose="A chat between a dojo's team and a family",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by=_SEEN_BY,
    fields={
        ("body", "author_name", "edited_at", "deleted_at"): personal(Category.IDENTITY),
        # The team member who wrote it, or pinned it, is someone else for the family's export.
        ("author", "pinned_by"): personal(Category.IDENTITY, export=False),
        "about_ninja": personal(Category.CHILD),
    },
    not_personal=[
        "id",
        "conversation",
        "side",
        "reply_to",
        "about_event",
        "first_contact",
        "created_at",
        "deleted_by",
        "thread_root",
        "also_to_channel",
        "pinned_at",
        "send_at",
        "answers",
        "by_email",
        "in_reply_to_mail",
        "attachments_dropped",
    ],
)

register(
    Participant,
    subjects={Subject.ACCOUNT: "user"},
    purpose="When someone last read a chat, and whether they muted it",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by="The account; the other side sees only that a message was read",
    fields={
        (
            "user",
            "last_read_at",
            "muted_until",
            "joined_at",
            "left_at",
            "is_admin",
            "opted_out",
            "pinned",
            "archived",
        ): personal(Category.IDENTITY)
    },
    not_personal=["id", "conversation", "side"],
)

register(
    Reaction,
    subjects={Subject.ACCOUNT: "user"},
    purpose="A reaction to a chat message",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by=_SEEN_BY,
    fields={("user", "emoji"): personal(Category.IDENTITY)},
    not_personal=["id", "message", "created_at"],
)

register(
    Delivery,
    subjects={Subject.ACCOUNT: "user"},
    purpose="Whether someone was told about a chat message, and how (what the dojo's team sees under its messages)",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by="The dojo's champion and mentors (under their own messages)" + _ORGANISATION,
    fields={("user", "outcome", "decided_at", "pushed_at"): personal(Category.IDENTITY)},
    not_personal=["id", "message", "mail", "created_at", "first_contact"],
)

register(
    PushSubscription,
    subjects={Subject.ACCOUNT: "user"},
    purpose="Sending notifications about chat messages to a device the account turned them on for",
    legal_basis=LegalBasis.CONSENT,
    retention="account",
    seen_by="The account (its devices on the chat's settings page)",
    fields={
        ("user", "device_label", "created_at", "last_used_at"): personal(Category.IDENTITY),
        # The push service's address and keys for one device: a secret of that device.
        ("endpoint", "endpoint_hash", "p256dh", "auth"): personal(Category.SECURITY, export=False),
    },
    not_personal=["id", "failures"],
)

register(
    ChatSettings,
    subjects={Subject.ACCOUNT: "user"},
    purpose="How often someone gets mail about new chat messages",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="account",
    seen_by="The account",
    fields={("user", "mail_frequency"): personal(Category.IDENTITY)},
    not_personal=["id"],
)

register(
    Mention,
    subjects={Subject.ACCOUNT: "user"},
    purpose="Telling a team member a message in a team chat names them",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by="The team chat's members" + _ORGANISATION,
    fields={"user": personal(Category.IDENTITY)},
    not_personal=["id", "message"],
)

register(
    Poll,
    subjects={Subject.ACCOUNT: "message__author"},
    purpose="A poll in a team chat",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by="The team chat's members" + _ORGANISATION,
    not_personal=["id", "message", "multiple", "anonymous", "event", "closes_at"],
)

register(
    PollOption,
    subjects={Subject.ACCOUNT: "poll__message__author"},
    purpose="A poll in a team chat",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by="The team chat's members" + _ORGANISATION,
    # The answers are the poll author's words, which can name people.
    fields={"text": personal(Category.IDENTITY)},
    not_personal=["id", "poll", "position", "availability"],
)

register(
    PollVote,
    subjects={Subject.ACCOUNT: "user"},
    purpose="Someone's answer to a poll in a team chat",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by="The team chat's members (only the counts for an anonymous poll)" + _ORGANISATION,
    fields={"user": personal(Category.IDENTITY)},
    not_personal=["id", "option", "created_at"],
)

register(
    SavedMessage,
    subjects={Subject.ACCOUNT: "user"},
    purpose="A team chat message someone saved for later, with their reminder",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by="The account",
    fields={("user", "remind_at", "reminded_at"): personal(Category.IDENTITY)},
    not_personal=["id", "message", "created_at"],
)

# The organisation's chat log shows a file's name and size, never the file.
register(
    Attachment,
    subjects={Subject.ACCOUNT: "message__author"},
    purpose="A file shared in a team chat",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="messages",
    seen_by="The team chat's members" + _ORGANISATION,
    fields={("file", "name"): personal(Category.IDENTITY)},
    not_personal=["id", "message", "size", "content_type", "created_at"],
)

register(
    VisitorRequest,
    subjects={Subject.EMAIL: "email"},
    purpose="A message someone without an account wrote to a dojo, until they confirm it from their mailbox",
    legal_basis=LegalBasis.LEGITIMATE_INTEREST,
    retention="visitor_request",
    seen_by="Nobody: it reaches the dojo's team only once confirmed",
    fields={
        ("name", "email", "body"): personal(Category.IDENTITY),
        # Only a hash of the link's token, which works as a password for the message: never exported.
        "token_hash": personal(Category.SECURITY, export=False),
    },
    not_personal=["id", "dojo", "language", "created_at"],
)
