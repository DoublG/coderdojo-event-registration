"""The organisation's *Reported chats* (DATA_MODEL_MESSAGES.md §32, decision
13): the chats someone reported, and only those, read-only. In the Ninjas area
(`accounts.organisation.require_area`). Opening one is an access entry in the
audit log."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render

from accounts.organisation import Area, require_area
from core.audit import log_access

from .models import Conversation, Side
from .queries import bubbles


@login_required
def reported_chats(request):
    require_area(request, Area.NINJAS)
    chats = Conversation.objects.filter(reported_at__isnull=False).select_related("dojo", "family", "reported_by")
    return render(
        request,
        "conversations/manage/reported_list.html",
        {"chats": chats.order_by("-reported_at"), "active": "reported_chats"},
    )


@login_required
def reported_chat(request, conversation_id):
    require_area(request, Area.NINJAS)
    conversation = get_object_or_404(
        Conversation.objects.select_related("dojo", "family", "reported_by"),
        pk=conversation_id,
        reported_at__isnull=False,
    )
    log_access(conversation)
    messages = list(conversation.messages.select_related("reply_to", "about_ninja", "about_event"))
    # Shown as the team sees it, without anyone's actions.
    items = bubbles(conversation, messages, request.user, Side.TEAM)
    return render(
        request,
        "conversations/manage/reported_detail.html",
        {"conversation": conversation, "bubbles": items, "active": "reported_chats", "read_only": True},
    )
