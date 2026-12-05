"""What every part of the chat's services shares: the limits and `ConversationError`."""

import logging
from datetime import timedelta

logger = logging.getLogger("conversations.services")

MAX_LENGTH = 5000

EDIT_MINUTES = 15

DELETE_HOURS = 24

# A family that hasn't heard from the team, or written, in this many days.
FIRST_CONTACT_DAYS = 30

UNREAD_CACHE_SECONDS = 300

MUTE_CHOICES = {"8h": timedelta(hours=8), "week": timedelta(days=7), "always": timedelta(days=365 * 100)}


class ConversationError(Exception):
    """A change that isn't allowed, with a message for the person."""
