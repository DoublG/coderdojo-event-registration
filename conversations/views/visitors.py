"""Visitors without an account (conversations.visitors): writing to a dojo, confirming, stopping the mails."""

from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _

from dojos.models import Dojo

from .. import access, visitors
from ..forms import (
    VisitorMessageForm,
)
from ..services import ConversationError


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
