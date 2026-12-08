"""The organisation's chat pages (DATA_MODEL_MESSAGES.md §32, decision 13).

*Reported chats*, in the Ninjas area: the chats someone reported, with the
reason. *Chat log*, in the Communication area next to the mail log: every
chat between a dojo and families or visitors, newest activity first, and a
page per chat with its messages, to answer "did the dojo answer?" and to
follow up on a complaint. Never the team's own chats (channels, direct
messages): those only through the Django admin, for emergencies. Both are
read-only (`accounts.organisation.require_area`), and opening a
chat on either is an access entry in the audit log."""

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render

from accounts.organisation import Area, require_area
from core.audit import log_access

from .models import Conversation, Side
from .queries import bubbles, log_titles

# The kinds on the chat log: everything between a dojo and families or
# visitors, never the team's own chats.
LOG_KINDS = [(value, label) for value, label in Conversation.KIND_CHOICES if value not in Conversation.TEAM_KINDS]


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


# --- the chat log: every chat, newest activity first -------------------------------

CHAT_LOG_PAGE_SIZE = 50


@login_required
def chat_log(request):
    """Every chat between a dojo and families or visitors, newest activity
    first, filtered by a name or address (the family, the visitor, a team
    member, a group's name, the dojo) and the kind of chat. The messages are on each chat's own page."""
    require_area(request, Area.COMMUNICATION)
    query = request.GET.get("q", "").strip()
    kind = request.GET.get("kind", "")
    chats = (
        Conversation.objects.exclude(kind__in=Conversation.TEAM_KINDS)
        .select_related("dojo", "family", "event")
        .annotate(message_count=Count("messages", filter=Q(messages__send_at__isnull=True)))
        .order_by("-last_message_at", "-pk")
    )
    if query:
        people = (
            Q(participants__user__email__icontains=query)
            | Q(participants__user__first_name__icontains=query)
            | Q(participants__user__last_name__icontains=query)
        )
        matching = Conversation.objects.filter(
            people
            | Q(dojo__name__icontains=query)
            | Q(title__icontains=query)
            | Q(visitor_name__icontains=query)
            | Q(visitor_email__icontains=query)
        ).values("pk")
        chats = chats.filter(pk__in=matching)
    if kind in dict(LOG_KINDS):
        chats = chats.filter(kind=kind)
    else:
        kind = ""
    page = Paginator(chats, CHAT_LOG_PAGE_SIZE).get_page(request.GET.get("page"))
    titles = log_titles(list(page.object_list))
    for chat in page.object_list:
        chat.log_title = titles.get(chat.pk, "")
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "conversations/manage/chat_log.html",
        {
            "active": "chat_log",
            "page": page,
            "filter_query": params.urlencode(),
            "query": query,
            "kind": kind,
            "kinds": LOG_KINDS,
        },
    )


@login_required
def chat_log_detail(request, conversation_id):
    """One chat between a dojo and families or visitors: who's in it and its
    messages, as the team sees them (whether the family was told), read-only;
    a team chat is a 404. Every opening is recorded in the audit log: the
    messages are about people."""
    require_area(request, Area.COMMUNICATION)
    conversation = get_object_or_404(
        Conversation.objects.exclude(kind__in=Conversation.TEAM_KINDS).select_related(
            "dojo", "family", "event", "reported_by", "created_by"
        ),
        pk=conversation_id,
    )
    log_access(conversation)
    messages = list(conversation.messages.select_related("reply_to", "about_ninja", "about_event"))
    members = conversation.participants.filter(left_at__isnull=True).select_related("user")
    return render(
        request,
        "conversations/manage/chat_log_detail.html",
        {
            "active": "chat_log",
            "conversation": conversation,
            "title": log_titles([conversation])[conversation.pk],
            "members": members.order_by("side", "user__first_name", "user__last_name"),
            "message_count": sum(1 for m in messages if m.send_at is None),
            "bubbles": bubbles(conversation, messages, request.user, Side.TEAM),
            "read_only": True,
        },
    )
