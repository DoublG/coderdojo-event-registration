"""Team chats: new chats and channels, a chat's info, threads, polls, scheduled and saved messages."""

from datetime import timedelta

from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from dojos.models import Dojo
from events.models import Event

from .. import access, services
from ..forms import (
    AddMembersForm,
    AvailabilityPollForm,
    ChannelSettingsForm,
    DirectMessageForm,
    NewChannelForm,
    NewGroupForm,
    PollForm,
)
from ..models import Conversation, Poll, Side
from ..queries import chat_title
from ..services import ConversationError
from .chats import _bubble_response, _message_for
from .common import _chat_url, _htmx, _int, _page, _require_chat_user, _shell
from .groups import _dojo_chat_info, _files_of, _group_info


def _require_team_member(request, dojo: Dojo) -> None:
    from accounts.sign_in import meets_requirement

    if not access.is_team_member(request.user, dojo) or not meets_requirement(request):
        raise Http404


@login_required
def chat_new(request, dojo_id):
    """A new team channel, or a direct message to team members."""
    user = _require_chat_user(request)
    dojo = get_object_or_404(Dojo, pk=dojo_id)
    _require_team_member(request, dojo)
    team = access.team_accounts(dojo).exclude(pk=user.pk).order_by("first_name", "last_name")
    action = request.POST.get("action")
    channel_form = NewChannelForm(request.POST if action == "channel" else None, team=team)
    direct_form = DirectMessageForm(request.POST if action == "direct" else None, team=team)
    group_form = (
        NewGroupForm(
            request.POST if action == "group" else None,
            children=access.reachable_children(dojo).order_by("name", "family_name"),
        )
        if access.is_team(user, dojo)
        else None
    )
    form = {"channel": channel_form, "direct": direct_form, "group": group_form}.get(action or "")
    if form is not None and form.is_valid():
        try:
            if action == "group":
                conversation = services.create_group(
                    dojo, user, form.cleaned_data["title"], form.cleaned_data["children"]
                )
            elif action == "channel":
                conversation = services.create_channel(
                    dojo,
                    user,
                    form.cleaned_data["title"],
                    form.cleaned_data["members"],
                    form.cleaned_data["description"],
                )
            else:
                conversation = services.start_direct(dojo, user, form.cleaned_data["members"])
        except ConversationError as error:
            form.add_error(None, str(error))
        else:
            return redirect(_chat_url(conversation))
    return render(
        request,
        "conversations/new_team_chat.html",
        {
            "channel_form": channel_form,
            "direct_form": direct_form,
            "group_form": group_form,
            **_shell(request, dojo),
            "dojo": dojo,
        },
    )


@login_required
def chat_session_team(request, dojo_id, event_id):
    """Message the session's team: its channel, made on first use."""
    _require_chat_user(request)
    dojo = get_object_or_404(Dojo, pk=dojo_id)
    _require_team_member(request, dojo)
    event = get_object_or_404(Event, pk=event_id, dojo=dojo)
    conversation = services.session_channel(event)
    if not access.is_joined(request.user, conversation):
        flash.info(request, _("You're not on this session's team, so you're not in its channel."))
        return redirect("chat_home")
    return redirect(_chat_url(conversation))


@login_required
def chat_info(request, conversation_id):
    """A team chat's members, and for a picked channel's admins: rename it,
    add and remove members. Anyone may leave a picked channel or a direct
    message between more than two."""
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    if conversation.is_group:
        if side != Side.TEAM:
            raise Http404
        return _group_info(request, conversation, side)
    if not conversation.is_team_chat:
        return _dojo_chat_info(request, conversation, side)
    current = services.members(conversation)
    candidates = access.team_accounts(conversation.dojo).exclude(pk__in=current.values("pk"))
    action = request.POST.get("action")
    settings_form = ChannelSettingsForm(
        request.POST if action == "rename" else None,
        initial={"title": conversation.title, "description": conversation.description},
    )
    add_form = AddMembersForm(request.POST if action == "add" else None, candidates=candidates)
    if request.method == "POST":
        try:
            if action == "rename" and settings_form.is_valid():
                services.rename(
                    conversation, user, settings_form.cleaned_data["title"], settings_form.cleaned_data["description"]
                )
                flash.success(request, _("Saved."))
                return redirect("chat_info", conversation_id=conversation.pk)
            if action == "add" and add_form.is_valid():
                services.add_members(conversation, user, add_form.cleaned_data["members"])
                flash.success(request, _("Added."))
                return redirect("chat_info", conversation_id=conversation.pk)
            if action == "remove":
                member = get_object_or_404(current, pk=_int(request.POST.get("user")))
                services.remove_member(conversation, user, member)
                flash.success(request, _("Removed from the channel."))
                return redirect("chat_info", conversation_id=conversation.pk)
            if action == "leave":
                services.leave(conversation, user)
                flash.success(request, _("You left the chat."))
                return redirect("chat_home")
        except ConversationError as error:
            flash.error(request, str(error))
            return redirect("chat_info", conversation_id=conversation.pk)
    is_admin = conversation.participants.filter(user=user, is_admin=True, left_at__isnull=True).exists() or (
        conversation.dojo.memberships.managers().filter(user=user, role="champion").exists()
    )
    manual = conversation.kind == Conversation.TEAM_CHANNEL and conversation.follows == Conversation.MANUAL
    return render(
        request,
        "conversations/info.html",
        {
            **_shell(request, conversation.dojo, side),
            "conversation": conversation,
            "title": chat_title(conversation, user, side),
            "members": list(current),
            "admins": set(
                conversation.participants.filter(is_admin=True, left_at__isnull=True).values_list("user_id", flat=True)
            ),
            "can_manage": manual and is_admin,
            "can_leave": services.can_leave(conversation),
            "settings_form": settings_form,
            "add_form": add_form if candidates.exists() else None,
            "participant": conversation.participants.filter(user=user).first(),
            "files": _files_of(conversation),
        },
    )


@login_required
def chat_thread(request, conversation_id, message_id):
    """A thread under a team chat message: the message and its replies."""
    _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    root = get_object_or_404(conversation.messages, pk=message_id, thread_root__isnull=True)
    if not conversation.is_team_chat:
        raise Http404
    return _page(request, conversation=conversation, side=side, thread_root=root)


@login_required
@require_POST
def chat_message_pin(request, message_id):
    _require_chat_user(request)
    message, conversation, side = _message_for(request, message_id)
    try:
        services.pin(message, request.user)
    except ConversationError as error:
        flash.error(request, str(error))
    return redirect(_chat_url(conversation) + f"#message-{message.pk}")


@login_required
def chat_poll_new(request, conversation_id):
    """A poll, or "who's available for a session?", in a team chat."""
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    if not conversation.is_team_chat or conversation.is_closed:
        raise Http404
    sessions = (
        Event.objects.listed().filter(dojo=conversation.dojo, start_time__gte=timezone.now()).order_by("start_time")
    )
    action = request.POST.get("action")
    poll_form = PollForm(request.POST if action == "poll" else None)
    availability_form = AvailabilityPollForm(request.POST if action == "availability" else None, sessions=sessions)
    form = poll_form if action == "poll" else availability_form if action == "availability" else None
    if form is not None and form.is_valid():
        try:
            if action == "poll":
                days = form.cleaned_data.get("closes")
                message = services.create_poll(
                    conversation,
                    user,
                    form.cleaned_data["question"],
                    form.option_lines(),
                    multiple=form.cleaned_data["multiple"],
                    anonymous=form.cleaned_data["anonymous"],
                    closes_at=timezone.now() + timedelta(days=int(days)) if days else None,
                )
            else:
                message = services.create_availability_poll(conversation, user, form.cleaned_data["event"])
        except ConversationError as error:
            form.add_error(None, str(error))
        else:
            return redirect(_chat_url(conversation) + f"#message-{message.pk}")
    return render(
        request,
        "conversations/new_poll.html",
        {
            **_shell(request, conversation.dojo, side),
            "conversation": conversation,
            "title": chat_title(conversation, user, side),
            "poll_form": poll_form,
            "availability_form": availability_form if sessions.exists() else None,
        },
    )


def _poll_for(request, poll_id) -> tuple[Poll, Conversation, str]:
    poll = get_object_or_404(Poll.objects.select_related("message", "event"), pk=poll_id)
    conversation, side = access.readable_conversation(request, poll.message.conversation_id)
    return poll, conversation, side


@login_required
@require_POST
def chat_poll_vote(request, poll_id):
    _require_chat_user(request)
    poll, conversation, side = _poll_for(request, poll_id)
    try:
        services.vote(poll, request.user, [i for i in map(_int, request.POST.getlist("option")) if i is not None])
    except ConversationError as error:
        flash.error(request, str(error))
    if _htmx(request):
        return _bubble_response(request, poll.message, conversation, side)
    return redirect(_chat_url(conversation) + f"#message-{poll.message_id}")


@login_required
@require_POST
def chat_poll_add_team(request, poll_id):
    _require_chat_user(request)
    poll, conversation, _side = _poll_for(request, poll_id)
    try:
        added = services.add_yes_to_team(poll, request.user)
    except ConversationError as error:
        flash.error(request, str(error))
    else:
        flash.success(
            request,
            ngettext(
                "%(count)s person added to the session's team.",
                "%(count)s people added to the session's team.",
                added,
            )
            % {"count": added},
        )
    return redirect(_chat_url(conversation) + f"#message-{poll.message_id}")


@login_required
@require_POST
def chat_message_cancel(request, message_id):
    """Cancel a message of your own that hasn't been sent yet."""
    _require_chat_user(request)
    message, conversation, _side = _message_for(request, message_id)
    try:
        services.cancel_scheduled(message, request.user)
    except ConversationError as error:
        flash.error(request, str(error))
    else:
        flash.success(request, _("Cancelled: it won't be sent."))
    return redirect(_chat_url(conversation))


@login_required
@require_POST
def chat_message_save(request, message_id):
    _require_chat_user(request)
    message, conversation, side = _message_for(request, message_id)
    try:
        if request.POST.get("remind"):
            services.remind(message, request.user, request.POST["remind"])
            flash.success(request, _("We'll remind you of this message."))
        else:
            services.toggle_save(message, request.user)
    except ConversationError as error:
        flash.error(request, str(error))
    if _htmx(request):
        return _bubble_response(request, message, conversation, side)
    return redirect(_chat_url(conversation) + f"#message-{message.pk}")


@login_required
def chat_saved(request):
    """The team chat messages you saved, and their reminders."""
    from ..models import SavedMessage

    user = _require_chat_user(request)
    rows = [
        saved
        for saved in SavedMessage.objects.filter(user=user)
        .select_related("message__conversation__dojo")
        .order_by("-created_at")
        if not saved.message.is_deleted and access.side_in(user, saved.message.conversation) == Side.TEAM
    ]
    return render(request, "conversations/saved.html", {"saved": rows})
