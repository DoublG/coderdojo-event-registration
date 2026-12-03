"""The chat app's pages (DATA_MODEL_MESSAGES.md §32): /chat/.

A chat someone can't read is a 404 (`access.readable_conversation`). Sending,
editing, deleting and reacting work over htmx (a fragment back) and without
JavaScript (a plain POST and a redirect to the chat)."""

import json
from datetime import timedelta

from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from accounts.models import Ninja, User
from dojos.models import Dojo
from events.models import Event

from . import access, push, services, visitors
from .forms import (
    AddChildrenForm,
    AddMembersForm,
    AvailabilityPollForm,
    ChannelSettingsForm,
    ChatSettingsForm,
    ComposeForm,
    DirectMessageForm,
    EditMessageForm,
    NewChannelForm,
    NewGroupForm,
    PollForm,
    ReportChatForm,
    VisitorMessageForm,
)
from .models import Conversation, Message, Poll, Side
from .queries import about_choices, bubbles, chat_list, chat_title, pinned, thread, timeline
from .services import MUTE_CHOICES, ConversationError


def _htmx(request: HttpRequest) -> bool:
    return bool(request.headers.get("HX-Request"))


def _require_chat_user(request: HttpRequest) -> User:
    if not access.can_chat(request.user):
        raise Http404
    return request.user


def _oldest_message_id(items) -> int | None:
    """The first message on a page (a page can start with a mail tile)."""
    return next((item.message.pk for item in items if not item.is_mail), None)


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _compose_form(conversation: Conversation, data=None, initial=None, files=None) -> ComposeForm:
    choices = about_choices(conversation)
    return ComposeForm(
        data,
        files,
        initial=initial,
        children=choices["children"],
        sessions=choices["sessions"],
        team_chat=conversation.is_team_chat,
    )


def _chat_url(conversation: Conversation) -> str:
    return reverse("chat_conversation", args=[conversation.pk])


def _shell(request: HttpRequest, dojo: Dojo | None, side: str | None = Side.TEAM) -> dict:
    """Which page shell a chat page goes in: a dojo's admin area
    (conversations/_admin_base.html, the sidebar and bell of
    dojos/_admin_base.html) when it's that dojo's team at work, else the
    public site's (conversations/_public_base.html, the default). Access to
    the chat itself is checked before this; this only decides the frame, so
    someone the admin area turns away (`require_dojo_access`: no managing
    membership, or below the sign-in policy) gets the public one."""
    from dojos.access import require_dojo_access
    from dojos.views import _admin_context

    if dojo is None or side != Side.TEAM:
        return {}
    try:
        dojo_access = require_dojo_access(request, dojo.pk)
    except Http404:
        return {}
    return {
        "chat_base": "conversations/_admin_base.html",
        "chat_admin": True,
        "active": "chats",
        "chats_url": reverse("chat_dojo", args=[dojo.pk]),
        **_admin_context(request, dojo_access),
    }


def _admin_rows(rows: dict, dojo_id: int) -> dict:
    """The chat list in a dojo's admin area: only that dojo's chats, and
    only the team's side of them (a team member's own family chats stay in
    the chat app, /chat/)."""
    rows = {key: [row for row in section if row.conversation.dojo_id == dojo_id] for key, section in rows.items()}
    rows["family"] = rows["family_groups"] = []
    for key in ("pinned", "archived"):
        rows[key] = [row for row in rows[key] if row.side == Side.TEAM]
    return rows


def _page(request, *, conversation=None, side=None, form=None, before=None, status=200, thread_root=None, dojo=None):
    """The chat app: the list, and the open chat (or one of its threads)
    when there is one. In a dojo's admin area (`_shell`: a chat the team
    reads, or `dojo` for /dojos/<id>/chats/) the list is only that dojo's."""
    user = request.user
    shell = _shell(request, conversation.dojo if conversation else dojo, side if conversation else Side.TEAM)
    if not shell:
        # The family's Announcements follow its children's dojos on every
        # page with the list, an open chat too, not only /chat/.
        services.join_family_announcements(user)
    rows = chat_list(user)
    team_dojos = list(Dojo.objects.filter(pk__in=access.managed_dojo_ids(user)).order_by("name"))
    if shell:
        rows = _admin_rows(rows, shell["dojo"].pk)
        team_dojos = [d for d in team_dojos if d.pk == shell["dojo"].pk]
    context = {
        "rows": rows,
        "conversation": conversation,
        "side": side,
        "open_id": conversation.pk if conversation else None,
        "today": timezone.localdate().isoformat(),
        "team_dojos": team_dojos,
        **shell,
    }
    if conversation is None:
        context["dojos_to_write"] = [] if shell else _dojos_to_write(user, rows)
    else:
        if thread_root is not None:
            items, has_more = thread(conversation, thread_root, user, side), False
        else:
            items, has_more = timeline(conversation, user, side, before=before)
        reply_to = None
        if (reply_id := _int(request.GET.get("reply"))) is not None:
            reply_to = conversation.messages.filter(pk=reply_id, deleted_at__isnull=True).first()
        initial = {
            "about_ninja": _int(request.GET.get("ninja")),
            "about_event": _int(request.GET.get("event")),
            "reply_to": reply_to.pk if reply_to else None,
            "thread_root": thread_root.pk if thread_root else None,
            "answers": _int(request.GET.get("answers")),
        }
        answering = None
        if initial["answers"] is not None and conversation.kind == Conversation.DOJO_CHAT and side == Side.FAMILY:
            answering = Message.objects.filter(
                pk=initial["answers"],
                conversation__dojo=conversation.dojo,
                conversation__kind__in=Conversation.GROUP_KINDS,
                conversation__participants__user=user,
            ).first()
        context.update(
            {
                "title": chat_title(conversation, user, side),
                "scheduled": list(services.scheduled_for(conversation, user))
                if conversation.is_team_chat or (conversation.is_group and side == Side.TEAM)
                else [],
                "can_post": not (conversation.is_group and side == Side.FAMILY),
                "participant_row": conversation.participants.filter(user=user).first(),
                "answering": answering,
                "thread_root": thread_root,
                "pinned": pinned(conversation),
                "members": list(services.members(conversation)) if conversation.is_team_chat else [],
                "bubbles": items,
                "has_more": has_more,
                "oldest_id": _oldest_message_id(items),
                "form": form or _compose_form(conversation, initial=initial),
                "reply_to": reply_to,
                "mute_choices": list(MUTE_CHOICES),
                "children": about_choices(conversation)["children"] if side == Side.TEAM else [],
            }
        )
        if before is None:
            services.mark_read(conversation, user, side)
    return render(request, "conversations/chat.html", context, status=status)


def _dojos_to_write(user: User, rows) -> list[Dojo]:
    """The family's dojos it has no chat with yet (its children's home dojos)."""
    have = {row.conversation.dojo_id for row in rows["family"]}
    homes = Dojo.objects.public().filter(pk__in=Ninja.objects.of_guardian(user).values("home_dojo")).order_by("name")
    return [dojo for dojo in homes if dojo.pk not in have]


def _team_dojos(user: User) -> list[Dojo]:
    """The dojos whose team chats `user` is in, each with its `#team` made
    the first time it's needed."""
    dojos = list(Dojo.objects.filter(pk__in=access.managed_dojo_ids(user)).order_by("name"))
    for dojo in dojos:
        services.team_channel(dojo)
    return dojos


@login_required
def chat_home(request):
    user = _require_chat_user(request)
    _team_dojos(user)
    for dojo in Dojo.objects.filter(pk__in=access.team_dojo_ids(user)):
        services.announcements(dojo)
    return _page(request)


@login_required
def chat_dojo(request, dojo_id):
    """The chats of one dojo, in its admin area (the sidebar's *Chats*)."""
    from dojos.access import require_dojo_access

    _require_chat_user(request)
    dojo = require_dojo_access(request, dojo_id).dojo
    services.team_channel(dojo)
    services.announcements(dojo)
    return _page(request, dojo=dojo)


@login_required
def chat_conversation(request, conversation_id):
    _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    before = _int(request.GET.get("before"))
    if before is not None and _htmx(request):
        items, has_more = timeline(conversation, request.user, side, before=before)
        return render(
            request,
            "conversations/partials/_older.html",
            {
                "bubbles": items,
                "has_more": has_more,
                "oldest_id": _oldest_message_id(items),
                "conversation": conversation,
                "side": side,
                "today": timezone.localdate().isoformat(),
            },
        )
    return _page(request, conversation=conversation, side=side, before=before)


@login_required
def chat_with_dojo(request, dojo_id):
    """Message this dojo: the family's chat with it, made on first use."""
    user = _require_chat_user(request)
    dojo = get_object_or_404(Dojo, pk=dojo_id)
    try:
        conversation = services.open_as_family(user, dojo)
    except ConversationError:
        raise Http404 from None
    return redirect(_with_query(_chat_url(conversation), request))


@login_required
def chat_with_family(request, dojo_id, family_id):
    """Message the family (a team member): that family's chat with the dojo."""
    user = _require_chat_user(request)
    dojo = get_object_or_404(Dojo, pk=dojo_id)
    family = get_object_or_404(User, pk=family_id)
    _require_team(request, dojo)
    try:
        conversation = services.open_as_team(user, dojo, family)
    except ConversationError:
        raise Http404 from None
    return redirect(_with_query(_chat_url(conversation), request))


@login_required
def chat_with_child(request, dojo_id, ninja_id):
    """Message the family of a child: straight to the chat when the child has
    one parent or legal guardian, otherwise a choice between them."""
    _require_chat_user(request)
    dojo = get_object_or_404(Dojo, pk=dojo_id)
    _require_team(request, dojo)
    ninja = get_object_or_404(access.reachable_children(dojo), pk=ninja_id)
    families = list(access.family_accounts_of(ninja))
    if len(families) == 1:
        url = reverse("chat_with_family", args=[dojo.pk, families[0].pk])
        return redirect(f"{url}?ninja={ninja.pk}")
    return render(
        request,
        "conversations/pick_family.html",
        {"ninja": ninja, "families": families, **_shell(request, dojo), "dojo": dojo},
    )


def _require_team(request, dojo: Dojo) -> None:
    from accounts.sign_in import meets_requirement

    if not access.is_team(request.user, dojo) or not meets_requirement(request):
        raise Http404


def _with_query(url: str, request) -> str:
    keep = {key: request.GET[key] for key in ("ninja", "event", "answers") if _int(request.GET.get(key)) is not None}
    if not keep:
        return url
    return url + "?" + "&".join(f"{key}={value}" for key, value in keep.items())


@login_required
@require_POST
def chat_send(request, conversation_id):
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    form = _compose_form(conversation, request.POST, files=request.FILES)
    if form.is_valid():
        data = form.cleaned_data
        reply_to = conversation.messages.filter(pk=data.get("reply_to")).first() if data.get("reply_to") else None
        root = (
            conversation.messages.filter(pk=data.get("thread_root"), thread_root__isnull=True).first()
            if data.get("thread_root")
            else None
        )
        answers = Message.objects.filter(pk=data.get("answers")).first() if data.get("answers") else None
        ninja = Ninja.objects.filter(pk=data.get("about_ninja")).first() if data.get("about_ninja") else None
        event = Event.objects.filter(pk=data.get("about_event")).first() if data.get("about_event") else None
        try:
            message = services.write(
                conversation,
                user,
                data["body"],
                side=side,
                reply_to=reply_to,
                about_ninja=ninja,
                about_event=event,
                thread_root=root,
                also_to_channel=bool(data.get("also_to_channel")),
                send_at=data.get("send_at"),
                attachment=data.get("attachment"),
                answers=answers,
            )
        except ConversationError as error:
            form.add_error("body", str(error))
        else:
            if message.send_at is not None:
                flash.success(
                    request,
                    _("Your message goes out on %(when)s.") % {"when": date_format(message.send_at, "j F H:i")},
                )
                target = reverse("chat_thread", args=[conversation.pk, root.pk]) if root else _chat_url(conversation)
                if _htmx(request):
                    response = HttpResponse(status=204)
                    response["HX-Redirect"] = target
                    return response
                return redirect(target)
            if _htmx(request):
                bubble = bubbles(conversation, [message], user, side)[0]
                html = render_to_string(
                    "conversations/partials/_message.html",
                    {"bubble": bubble, "conversation": conversation, "side": side},
                    request=request,
                )
                compose = render_to_string(
                    "conversations/partials/_compose.html",
                    {
                        "form": _compose_form(conversation, initial={"thread_root": root.pk if root else None}),
                        "conversation": conversation,
                        "side": side,
                        "thread_root": root,
                        "oob": True,
                    },
                    request=request,
                )
                return HttpResponse(html + compose)
            if root is not None:
                return redirect(reverse("chat_thread", args=[conversation.pk, root.pk]) + "#latest")
            return redirect(_chat_url(conversation) + "#latest")
    if _htmx(request):
        response = render(
            request, "conversations/partials/_compose.html", {"form": form, "conversation": conversation, "side": side}
        )
        response["HX-Retarget"] = "#chat-compose"
        response["HX-Reswap"] = "outerHTML"
        return response
    return _page(request, conversation=conversation, side=side, form=form, status=400)


def _message_for(request, message_id) -> tuple[Message, Conversation, str]:
    message = get_object_or_404(Message.objects.select_related("conversation"), pk=message_id)
    conversation, side = access.readable_conversation(request, message.conversation_id)
    return message, conversation, side


def _bubble_response(request, message: Message, conversation: Conversation, side: str, editing=None):
    message.refresh_from_db()
    bubble = bubbles(conversation, [message], request.user, side)[0]
    return render(
        request,
        "conversations/partials/_message.html",
        {"bubble": bubble, "conversation": conversation, "side": side, "editing": editing},
    )


@login_required
def chat_message_edit(request, message_id):
    _require_chat_user(request)
    message, conversation, side = _message_for(request, message_id)
    if request.method == "POST":
        form = EditMessageForm(request.POST)
        if form.is_valid():
            try:
                services.edit(message, request.user, form.cleaned_data["body"])
            except ConversationError as error:
                form.add_error("body", str(error))
            else:
                if _htmx(request):
                    return _bubble_response(request, message, conversation, side)
                return redirect(_chat_url(conversation) + f"#message-{message.pk}")
    else:
        if message.author_id != request.user.pk or message.is_deleted:
            raise Http404
        form = EditMessageForm(initial={"body": message.body})
    if _htmx(request):
        return _bubble_response(request, message, conversation, side, editing=form)
    return render(
        request,
        "conversations/edit_message.html",
        {"form": form, "message": message, "conversation": conversation, **_shell(request, conversation.dojo, side)},
    )


@login_required
@require_POST
def chat_message_delete(request, message_id):
    _require_chat_user(request)
    message, conversation, side = _message_for(request, message_id)
    try:
        services.delete(message, request.user, side)
    except ConversationError as error:
        flash.error(request, str(error))
    if _htmx(request):
        return _bubble_response(request, message, conversation, side)
    return redirect(_chat_url(conversation) + f"#message-{message.pk}")


@login_required
@require_POST
def chat_message_react(request, message_id):
    _require_chat_user(request)
    message, conversation, side = _message_for(request, message_id)
    try:
        services.react(message, request.user, request.POST.get("emoji", ""))
    except ConversationError as error:
        flash.error(request, str(error))
    if _htmx(request):
        return _bubble_response(request, message, conversation, side)
    return redirect(_chat_url(conversation) + f"#message-{message.pk}")


@login_required
@require_POST
def chat_visitor_block(request, conversation_id):
    """The team blocks a visitor chat's address, or lets it write again."""
    _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    if side != Side.TEAM or not conversation.is_visitor_chat:
        raise Http404
    if request.POST.get("action") == "unblock":
        visitors.unblock(conversation)
        flash.success(request, _("The address can write to your dojo again."))
    else:
        visitors.block(conversation, request.user)
        flash.success(request, _("Blocked. Nothing more from this address reaches your dojo, and it isn't told."))
    return redirect(_chat_url(conversation))


@login_required
@require_POST
def chat_mark_done(request, conversation_id):
    _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    if side != Side.TEAM:
        raise Http404
    services.mark_done(conversation)
    flash.success(request, _("Marked as done."))
    return redirect(_chat_url(conversation))


@login_required
@require_POST
def chat_mute(request, conversation_id):
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    try:
        services.mute(conversation, user, side, request.POST.get("until", ""))
    except ConversationError as error:
        flash.error(request, str(error))
    else:
        flash.success(
            request,
            _("Mail about this chat is on again.")
            if request.POST.get("until") == "off"
            else _("No mail about this chat for now. New messages still show here."),
        )
    return redirect(_chat_url(conversation))


@login_required
def chat_report(request, conversation_id):
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    form = ReportChatForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.report(conversation, user, form.cleaned_data["reason"])
        except ConversationError as error:
            form.add_error("reason", str(error))
        else:
            flash.success(request, _("Thank you. CoderDojo Belgium will look at this chat."))
            return redirect(_chat_url(conversation))
    return render(
        request,
        "conversations/report.html",
        {"form": form, "conversation": conversation, "side": side, **_shell(request, conversation.dojo, side)},
    )


@login_required
def chat_settings(request):
    """Mail about chats, and notifications on this person's devices (push)."""
    user = _require_chat_user(request)
    form = ChatSettingsForm(request.POST or None, initial={"mail_frequency": services.mail_frequency(user)})
    if request.method == "POST" and form.is_valid():
        services.set_mail_frequency(user, form.cleaned_data["mail_frequency"])
        flash.success(request, _("Saved."))
        return redirect("chat_settings")
    return render(
        request,
        "conversations/settings.html",
        {
            "form": form,
            "push_key": push.public_key(),
            "devices": list(user.push_subscriptions.all()),
        },
    )


def _json_body(request: HttpRequest) -> dict:
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


@login_required
@require_POST
def chat_push_subscribe(request):
    """This browser turned notifications on (`CoderDojo.initPush`): its push
    address and keys, as the browser's PushSubscription JSON."""
    user = _require_chat_user(request)
    if not push.is_on():
        raise Http404
    data = _json_body(request)
    keys = data.get("keys") if isinstance(data.get("keys"), dict) else {}
    try:
        services.add_device(
            user,
            str(data.get("endpoint") or ""),
            str(keys.get("p256dh") or ""),
            str(keys.get("auth") or ""),
            request.headers.get("User-Agent", ""),
        )
    except ConversationError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({"ok": True})


@login_required
@require_POST
def chat_push_unsubscribe(request):
    """This browser turned notifications off itself."""
    user = _require_chat_user(request)
    services.remove_device(user, endpoint=str(_json_body(request).get("endpoint") or ""))
    return JsonResponse({"ok": True})


@login_required
@require_POST
def chat_push_remove(request, device_id):
    """Remove a device from the list on the settings page."""
    user = _require_chat_user(request)
    if not services.remove_device(user, pk=device_id):
        raise Http404
    flash.success(request, _("That device no longer gets notifications."))
    return redirect("chat_settings")


@login_required
@require_POST
def chat_push_test(request):
    """Send a test notification to every device of this account."""
    user = _require_chat_user(request)
    if not push.is_on():
        raise Http404
    reached = push.test_push(user)
    if reached:
        flash.success(
            request,
            ngettext(
                "A test notification went to %(count)s device.",
                "A test notification went to %(count)s devices.",
                reached,
            )
            % {"count": reached},
        )
    else:
        flash.error(request, _("No device took the test notification. Turn notifications on again on that device."))
    return redirect("chat_settings")


# --- team chats ---------------------------------------------------------------------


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


# --- polls (team chats) --------------------------------------------------------------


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


# --- scheduled and saved messages (team chats) ----------------------------------------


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
    from .models import SavedMessage

    user = _require_chat_user(request)
    rows = [
        saved
        for saved in SavedMessage.objects.filter(user=user)
        .select_related("message__conversation__dojo")
        .order_by("-created_at")
        if not saved.message.is_deleted and access.side_in(user, saved.message.conversation) == Side.TEAM
    ]
    return render(request, "conversations/saved.html", {"saved": rows})


# --- files and links --------------------------------------------------------------------


@login_required
def chat_file(request, attachment_id):
    """A team chat file, to whoever may read the chat, from private storage
    (never a media URL). Images shown in the page, a PDF downloaded."""
    from django.http import FileResponse

    from .models import Attachment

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


# --- Announcements and announcement groups --------------------------------------------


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
    from .models import Delivery
    from .queries import _delivery_line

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


# --- chat info, pins, archive, search ----------------------------------------------------


def _files_of(conversation: Conversation):
    from .models import Attachment

    return list(
        Attachment.objects.filter(
            message__conversation=conversation, message__deleted_at__isnull=True, message__send_at__isnull=True
        )
        .select_related("message")
        .order_by("-created_at")[:50]
    )


def _dojo_chat_info(request, conversation: Conversation, side: str):
    """Chat info for a dojo chat: who reads it, and your own settings for it."""
    from .queries import about_choices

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
    from .forms import ChatSearchForm
    from .queries import readable_conversation_ids, search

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


# --- visitors without an account (conversations.visitors) ---------------------------


def chat_visitor_write(request, dojo_id):
    """Message this dojo, for someone who isn't logged in: a short form; the
    message reaches the dojo once it's confirmed from the mailbox. A logged-in
    adult goes to their own chat with the dojo instead."""
    dojo = get_object_or_404(Dojo.objects.public(), pk=dojo_id)
    if access.can_chat(request.user):
        return redirect("chat_with_dojo", dojo_id=dojo.pk)
    if request.GET.get("sent"):
        return render(request, "conversations/visitor_sent.html", {"dojo": dojo})
    form = VisitorMessageForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            if not data["website"]:
                visitors.request_message(
                    dojo,
                    name=data["name"],
                    email=data["email"],
                    body=data["message"],
                    language=request.LANGUAGE_CODE,
                    client=visitors.client_address(request),
                )
        except (visitors.VisitorError, ConversationError) as error:
            form.add_error(None, str(error))
        else:
            return redirect(f"{reverse('chat_visitor_write', args=[dojo.pk])}?sent=1")
    return render(request, "conversations/visitor_write.html", {"dojo": dojo, "form": form})


def chat_visitor_confirm(request, token):
    """The link in the confirmation mail: a page with a button (a mail
    scanner that opens links confirms nothing); the button sends it."""
    request_row = visitors.pending_request(token)
    if request.method == "POST":
        try:
            visitors.confirm(token)
        except (visitors.VisitorError, ConversationError) as error:
            return render(request, "conversations/visitor_confirm.html", {"error": str(error)}, status=400)
        dojo = request_row.dojo if request_row else None
        return render(request, "conversations/visitor_confirm.html", {"done": True, "dojo": dojo})
    if request_row is None:
        return render(
            request,
            "conversations/visitor_confirm.html",
            {"error": _("This link has expired or was already used. Write your message again.")},
            status=404,
        )
    return render(request, "conversations/visitor_confirm.html", {"pending": request_row, "dojo": request_row.dojo})


def chat_visitor_stop(request, token):
    """The link in the team's answers: no more mail from this chat."""
    conversation = visitors.chat_for_stop_token(token)
    if conversation is None:
        raise Http404
    if request.method == "POST":
        visitors.stop_mail(conversation)
        return render(request, "conversations/visitor_stop.html", {"dojo": conversation.dojo, "done": True})
    return render(request, "conversations/visitor_stop.html", {"dojo": conversation.dojo})
