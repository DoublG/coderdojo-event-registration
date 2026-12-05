"""Files and links, Announcements and announcement groups, chat info, pins, archive and search."""

from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from accounts.models import User
from dojos.models import Dojo
from events.models import Event

from .. import access, services
from ..forms import (
    AddChildrenForm,
)
from ..models import Conversation, Side
from ..queries import chat_title
from ..services import ConversationError
from .chats import _message_for, _require_team
from .common import _chat_url, _int, _require_chat_user, _shell


@login_required
def chat_file(request, attachment_id):
    """A team chat file, to whoever may read the chat, from private storage
    (never a media URL). Images shown in the page, a PDF downloaded."""
    from django.http import FileResponse

    from ..models import Attachment

    _require_chat_user(request)
    attachment = get_object_or_404(Attachment.objects.select_related("message"), pk=attachment_id)
    access.readable_conversation(request, attachment.message.conversation_id)
    if attachment.message.is_deleted:
        raise Http404
    response = FileResponse(
        attachment.file.open("rb"),
        content_type=attachment.content_type,
        as_attachment=not attachment.is_image,
        filename=attachment.name,
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, max-age=3600"
    return response


@login_required
def chat_leaving(request):
    """ "You're leaving the site": a link from a chat with a family to another
    website, so a phishing link can't pose as the dojo."""
    from urllib.parse import urlsplit

    target = request.GET.get("to", "")
    parts = urlsplit(target)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise Http404
    return render(request, "conversations/leaving.html", {"target": target, "host": parts.netloc})


@login_required
@require_POST
def chat_leave(request, conversation_id):
    """A family removes a dojo's Announcements (back with a new sign-up
    there) or leaves a group (never added back)."""
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    try:
        services.leave(conversation, user, side)
    except ConversationError as error:
        flash.error(request, str(error))
        return redirect(_chat_url(conversation))
    if conversation.kind == Conversation.ANNOUNCEMENTS:
        flash.success(
            request,
            _("Removed. %(dojo)s's Announcements come back when one of your children signs up for a session there.")
            % {"dojo": conversation.dojo.name},
        )
    else:
        flash.success(request, _("You left it. You won't get its messages any more."))
    return redirect("chat_home")


@login_required
def chat_session_families(request, dojo_id, event_id):
    """Message the session's families: its group, made on first use (with
    the waiting list when ?waiting=1)."""
    _require_chat_user(request)
    dojo = get_object_or_404(Dojo, pk=dojo_id)
    _require_team(request, dojo)
    event = get_object_or_404(Event, pk=event_id, dojo=dojo)
    conversation = services.session_families_group(event, include_waiting=request.GET.get("waiting") == "1")
    return redirect(_chat_url(conversation))


@login_required
def chat_message_info(request, message_id):
    """For the team: which families a group message reached, how, and who
    read it."""
    from ..models import Delivery
    from ..queries import _delivery_line

    _require_chat_user(request)
    message, conversation, side = _message_for(request, message_id)
    if side != Side.TEAM or not conversation.is_group:
        raise Http404
    reads = dict(conversation.participants.values_list("user_id", "last_read_at"))
    rows = []
    for delivery in (
        Delivery.objects.filter(message=message)
        .select_related("user", "mail")
        .order_by("user__first_name", "user__last_name")
    ):
        key, when = _delivery_line(delivery)
        read_at = reads.get(delivery.user_id)
        rows.append(
            {
                "name": delivery.user.get_full_name() or delivery.user.get_username(),
                "how": key,
                "when": when,
                "read": read_at is not None and read_at >= message.created_at,
            }
        )
    return render(
        request,
        "conversations/message_info.html",
        {
            **_shell(request, conversation.dojo, side),
            "message": message,
            "conversation": conversation,
            "rows": rows,
            "title": chat_title(conversation, request.user, side),
        },
    )


def _group_info(request, conversation: Conversation, side: str):
    """A group's families, for the team: in a picked group it adds the
    families of more children or takes one out."""
    picked = conversation.kind == Conversation.ANNOUNCEMENT_GROUP and conversation.follows == Conversation.MANUAL
    if conversation.is_group:
        services.sync_members(conversation)
    families = list(services.group_families(conversation))
    add_form = (
        AddChildrenForm(
            request.POST if request.POST.get("action") == "add" else None,
            children=access.reachable_children(conversation.dojo).order_by("name", "family_name"),
        )
        if picked
        else None
    )
    if request.method == "POST" and picked:
        try:
            if request.POST.get("action") == "add" and add_form is not None and add_form.is_valid():
                services.add_children(conversation, request.user, add_form.cleaned_data["children"])
                flash.success(request, _("Added."))
            elif request.POST.get("action") == "remove":
                family = get_object_or_404(User, pk=_int(request.POST.get("user")))
                services.remove_family(conversation, request.user, family)
                flash.success(request, _("Taken out of the group."))
        except ConversationError as error:
            flash.error(request, str(error))
        return redirect("chat_info", conversation_id=conversation.pk)
    return render(
        request,
        "conversations/group_info.html",
        {
            **_shell(request, conversation.dojo, side),
            "conversation": conversation,
            "title": chat_title(conversation, request.user, side),
            "families": families,
            "picked": picked,
            "add_form": add_form,
        },
    )


def _files_of(conversation: Conversation):
    from ..models import Attachment

    return list(
        Attachment.objects.filter(
            message__conversation=conversation, message__deleted_at__isnull=True, message__send_at__isnull=True
        )
        .select_related("message")
        .order_by("-created_at")[:50]
    )


def _dojo_chat_info(request, conversation: Conversation, side: str):
    """Chat info for a dojo chat: who reads it, and your own settings for it."""
    from ..queries import about_choices

    return render(
        request,
        "conversations/chat_about.html",
        {
            **_shell(request, conversation.dojo, side),
            "conversation": conversation,
            "side": side,
            "title": chat_title(conversation, request.user, side),
            "children": about_choices(conversation)["children"] if side == Side.TEAM else [],
            "team": list(access.team_members(conversation.dojo).order_by("first_name")) if side == Side.TEAM else [],
            "participant": conversation.participants.filter(user=request.user).first(),
        },
    )


@login_required
@require_POST
def chat_pin_chat(request, conversation_id):
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    try:
        pinned_now = services.pin_chat(conversation, user, side)
    except ConversationError as error:
        flash.error(request, str(error))
    else:
        flash.success(request, _("Pinned on top of your chats.") if pinned_now else _("Unpinned."))
    return redirect(_chat_url(conversation))


@login_required
@require_POST
def chat_archive(request, conversation_id):
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    if services.archive_chat(conversation, user, side):
        flash.success(request, _("Archived: it comes back when there's a new message."))
        return redirect("chat_home")
    flash.success(request, _("Back in your chats."))
    return redirect(_chat_url(conversation))


@login_required
def chat_search(request):
    """Search every chat you may read (conversations.queries.search)."""
    from ..forms import ChatSearchForm
    from ..queries import readable_conversation_ids, search

    user = _require_chat_user(request)
    form = ChatSearchForm(request.GET or None)
    results = []
    chat = None
    if form.is_valid():
        chat_id = form.cleaned_data.get("chat")
        if chat_id and chat_id in readable_conversation_ids(user):
            chat = Conversation.objects.select_related("dojo", "family").get(pk=chat_id)
        results = [
            {
                "message": message,
                "title": chat_title(
                    message.conversation, user, access.side_in(user, message.conversation) or Side.TEAM
                ),
                "url": (
                    reverse("chat_thread", args=[message.conversation_id, message.thread_root_id])
                    if message.thread_root_id
                    else _chat_url(message.conversation)
                )
                + f"#message-{message.pk}",
            }
            for message in search(
                user,
                form.cleaned_data.get("q") or "",
                conversation_id=chat.pk if chat else None,
                author=form.cleaned_data.get("author") or "",
                with_files=form.cleaned_data.get("files") or False,
            )
        ]
    return render(
        request,
        "conversations/search.html",
        {"form": form, "results": results, "chat": chat, "searched": form.is_valid() and request.GET},
    )
