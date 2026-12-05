"""Every change to a chat (DATA_MODEL_MESSAGES.md §32): opening a dojo chat,
writing, editing, deleting, reacting, reading, marking done, muting and
reporting. Views, the consumer and the mail jobs call these; nothing else
writes the models. A rule broken raises `ConversationError` with a message
for the person.

After a change that others should see right away, `_broadcast` tells every
reader's open chat app over the channel layer (best effort, like
`notifications.services.notify`), and their unread counts are cleared from
the cache; both on commit, so a rolled-back message never shows up.

The services live in modules by area; every name is re-exported here, so callers keep
using `services.write(...)` etc. A test that patches a name patches the module that holds it
(`services.live._broadcast`, `services.team.MAX_GROUP_FAMILIES`)."""

from .base import (  # noqa: F401
    DELETE_HOURS,
    EDIT_MINUTES,
    FIRST_CONTACT_DAYS,
    MAX_LENGTH,
    MUTE_CHOICES,
    UNREAD_CACHE_SECONDS,
    ConversationError,
    logger,
)
from .changes import MAX_PINS, delete, edit, pin, react  # noqa: F401
from .devices import MAX_DEVICES, _valid_key, add_device, device_label, endpoint_hash, remove_device  # noqa: F401
from .live import _after_change, _broadcast, _on_commit_update, _readers, _send_to_groups  # noqa: F401
from .opening import dojo_chat, open_as_family, open_as_team  # noqa: F401
from .polls import MAX_POLL_OPTIONS, add_yes_to_team, create_availability_poll, create_poll, vote  # noqa: F401
from .reading import (  # noqa: F401
    MAX_PINNED_CHATS,
    archive_chat,
    mail_frequency,
    mark_done,
    mark_read,
    mute,
    pin_chat,
    report,
    set_mail_frequency,
)
from .saved import remind, send_reminders, toggle_save  # noqa: F401
from .team import (  # noqa: F401
    MAX_DIRECT_MEMBERS,
    MAX_GROUP_FAMILIES,
    MAX_TITLE,
    TEAM_CHANNEL_TITLE,
    _after_membership,
    _families_of_children,
    _join,
    _leave,
    _require_admin,
    _sync_announcements,
    _sync_families,
    _take_in,
    _team_or_error,
    add_children,
    add_members,
    announcements,
    can_leave,
    create_channel,
    create_group,
    group_families,
    join_family_announcements,
    leave,
    members,
    remove_family,
    remove_member,
    rename,
    session_channel,
    session_families_group,
    start_direct,
    sync_dojo,
    sync_members,
    team_channel,
)
from .unread import _unread_key, clear_unread, unread_counts  # noqa: F401
from .writing import (  # noqa: F401
    _IMAGE_TYPES,
    SCHEDULE_MAX_DAYS,
    _attach,
    _check_about,
    _check_announcements_today,
    _check_answers,
    _check_first_contacts,
    _check_reply_and_thread,
    _check_send_at,
    _check_who_posts,
    _checked_body,
    _checked_text,
    _clean_body,
    _deliver,
    _deliveries,
    _first_contacts_today,
    _is_first_contact,
    _not_heard_recently,
    _recipients,
    _record_mentions,
    _ring_for_direct,
    _ring_the_bell,
    _tell_the_team,
    cancel_scheduled,
    mention_handles,
    mentioned_users,
    post_email_reply,
    publish_due,
    scheduled_for,
    write,
)
