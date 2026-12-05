"""The chat app's pages (DATA_MODEL_MESSAGES.md §32): /chat/.

A chat someone can't read is a 404 (`access.readable_conversation`). Sending,
editing, deleting and reacting work over htmx (a fragment back) and without
JavaScript (a plain POST and a redirect to the chat).

The pages live in modules by area (as `dojos/views/`); they're re-exported
here, so `urls.py` and other imports stay as they were."""

from .chats import (  # noqa: F401
    chat_conversation,
    chat_dojo,
    chat_home,
    chat_mark_done,
    chat_message_delete,
    chat_message_edit,
    chat_message_react,
    chat_mute,
    chat_push_remove,
    chat_push_subscribe,
    chat_push_test,
    chat_push_unsubscribe,
    chat_report,
    chat_send,
    chat_settings,
    chat_visitor_block,
    chat_with_child,
    chat_with_dojo,
    chat_with_family,
)
from .groups import (  # noqa: F401
    chat_archive,
    chat_file,
    chat_leave,
    chat_leaving,
    chat_message_info,
    chat_pin_chat,
    chat_search,
    chat_session_families,
)
from .team import (  # noqa: F401
    chat_info,
    chat_message_cancel,
    chat_message_pin,
    chat_message_save,
    chat_new,
    chat_poll_add_team,
    chat_poll_new,
    chat_poll_vote,
    chat_saved,
    chat_session_team,
    chat_thread,
)
from .visitors import (  # noqa: F401
    chat_visitor_confirm,
    chat_visitor_stop,
    chat_visitor_write,
)
