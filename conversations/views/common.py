"""Helpers every chat page shares: the shells, the list and the open chat (`_page`)."""

from django.http import Http404, HttpRequest
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone

from accounts.models import Ninja, User
from dojos.models import Dojo

from .. import access, services
from ..forms import (
    ComposeForm,
)
from ..models import Conversation, Message, Side
from ..queries import about_choices, chat_list, chat_title, pinned, thread, timeline
from ..services import MUTE_CHOICES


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
        context.update(_open_chat(request, conversation, side, form, before, thread_root))
        if before is None:
            services.mark_read(conversation, user, side)
    return render(request, "conversations/chat.html", context, status=status)


def _open_chat(request, conversation, side, form, before, thread_root) -> dict:
    """What `_page` shows of the open chat (or one of its threads): its
    bubbles, the compose box with what the link asks to prefill, and the
    team's extras."""
    user = request.user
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
    team_extras = conversation.is_team_chat or (conversation.is_group and side == Side.TEAM)
    return {
        "title": chat_title(conversation, user, side),
        "scheduled": list(services.scheduled_for(conversation, user)) if team_extras else [],
        "can_post": not (conversation.is_group and side == Side.FAMILY),
        "participant_row": conversation.participants.filter(user=user).first(),
        "answering": _answering(conversation, side, user, initial["answers"]),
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


def _answering(conversation, side, user, message_id):
    """The group message a family answers privately in its dojo chat
    (`?answers=`), when it's one of that dojo's it can read."""
    if message_id is None or conversation.kind != Conversation.DOJO_CHAT or side != Side.FAMILY:
        return None
    return Message.objects.filter(
        pk=message_id,
        conversation__dojo=conversation.dojo,
        conversation__kind__in=Conversation.GROUP_KINDS,
        conversation__participants__user=user,
    ).first()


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
