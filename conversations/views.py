"""The chat app's pages (DATA_MODEL_MESSAGES.md §32): /chat/.

A chat someone can't read is a 404 (`access.readable_conversation`). Sending,
editing, deleting and reacting work over htmx (a fragment back) and without
JavaScript (a plain POST and a redirect to the chat)."""

from django.contrib import messages as flash
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from accounts.models import Ninja, User
from dojos.models import Dojo
from events.models import Event

from . import access, services
from .forms import ChatSettingsForm, ComposeForm, EditMessageForm, ReportChatForm
from .models import Conversation, Message, Side
from .queries import about_choices, bubbles, chat_list, timeline
from .services import MUTE_CHOICES, ConversationError


def _htmx(request: HttpRequest) -> bool:
    return bool(request.headers.get("HX-Request"))


def _require_chat_user(request: HttpRequest) -> User:
    if not access.can_chat(request.user):
        raise Http404
    return request.user


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _compose_form(conversation: Conversation, data=None, initial=None) -> ComposeForm:
    choices = about_choices(conversation)
    return ComposeForm(data, initial=initial, children=choices["children"], sessions=choices["sessions"])


def _chat_url(conversation: Conversation) -> str:
    return reverse("chat_conversation", args=[conversation.pk])


def _page(request, *, conversation=None, side=None, form=None, before=None, status=200):
    """The chat app: the list, and the open chat when there is one."""
    user = request.user
    rows = chat_list(user)
    context = {
        "rows": rows,
        "conversation": conversation,
        "side": side,
        "open_id": conversation.pk if conversation else None,
        "today": timezone.localdate().isoformat(),
    }
    if conversation is None:
        context["dojos_to_write"] = _dojos_to_write(user, rows)
    else:
        items, has_more = timeline(conversation, user, side, before=before)
        reply_to = None
        if (reply_id := _int(request.GET.get("reply"))) is not None:
            reply_to = conversation.messages.filter(pk=reply_id, deleted_at__isnull=True).first()
        initial = {
            "about_ninja": _int(request.GET.get("ninja")),
            "about_event": _int(request.GET.get("event")),
            "reply_to": reply_to.pk if reply_to else None,
        }
        context.update(
            {
                "bubbles": items,
                "has_more": has_more,
                "oldest_id": items[0].message.pk if items else None,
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


@login_required
def chat_home(request):
    _require_chat_user(request)
    return _page(request)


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
                "oldest_id": items[0].message.pk if items else None,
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
    return render(request, "conversations/pick_family.html", {"dojo": dojo, "ninja": ninja, "families": families})


def _require_team(request, dojo: Dojo) -> None:
    from accounts.sign_in import meets_requirement

    if not access.is_team(request.user, dojo) or not meets_requirement(request):
        raise Http404


def _with_query(url: str, request) -> str:
    keep = {key: request.GET[key] for key in ("ninja", "event") if _int(request.GET.get(key)) is not None}
    if not keep:
        return url
    return url + "?" + "&".join(f"{key}={value}" for key, value in keep.items())


@login_required
@require_POST
def chat_send(request, conversation_id):
    user = _require_chat_user(request)
    conversation, side = access.readable_conversation(request, conversation_id)
    form = _compose_form(conversation, request.POST)
    if form.is_valid():
        data = form.cleaned_data
        reply_to = conversation.messages.filter(pk=data.get("reply_to")).first() if data.get("reply_to") else None
        ninja = Ninja.objects.filter(pk=data.get("about_ninja")).first() if data.get("about_ninja") else None
        event = Event.objects.filter(pk=data.get("about_event")).first() if data.get("about_event") else None
        try:
            message = services.write(
                conversation, user, data["body"], side=side, reply_to=reply_to, about_ninja=ninja, about_event=event
            )
        except ConversationError as error:
            form.add_error("body", str(error))
        else:
            if _htmx(request):
                bubble = bubbles(conversation, [message], user, side)[0]
                html = render_to_string(
                    "conversations/partials/_message.html",
                    {"bubble": bubble, "conversation": conversation, "side": side},
                    request=request,
                )
                compose = render_to_string(
                    "conversations/partials/_compose.html",
                    {"form": _compose_form(conversation), "conversation": conversation, "side": side, "oob": True},
                    request=request,
                )
                return HttpResponse(html + compose)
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
        request, "conversations/edit_message.html", {"form": form, "message": message, "conversation": conversation}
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
    return render(request, "conversations/report.html", {"form": form, "conversation": conversation, "side": side})


@login_required
def chat_settings(request):
    user = _require_chat_user(request)
    form = ChatSettingsForm(request.POST or None, initial={"mail_frequency": services.mail_frequency(user)})
    if request.method == "POST" and form.is_valid():
        services.set_mail_frequency(user, form.cleaned_data["mail_frequency"])
        flash.success(request, _("Saved."))
        return redirect("chat_settings")
    return render(request, "conversations/settings.html", {"form": form})
