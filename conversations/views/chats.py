"""The chat app itself: the list, a chat, writing in it, and the account's chat settings and devices."""

import json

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

from .. import access, push, services, visitors
from ..forms import (
    ChatSettingsForm,
    EditMessageForm,
    ReportChatForm,
)
from ..models import Conversation, Message, Side
from ..queries import bubbles, timeline
from ..services import ConversationError
from .common import (
    _chat_url,
    _compose_form,
    _htmx,
    _int,
    _oldest_message_id,
    _page,
    _require_chat_user,
    _shell,
    _team_dojos,
)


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
