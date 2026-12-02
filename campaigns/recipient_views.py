"""The *Recipients* step of a campaign or a dojo's mail: who gets it, with
search and pages, adding someone by hand and taking someone off
(campaigns.services: add_recipient, remove_recipient). Shared by the
organisation's page (campaigns.manage.campaigns.campaign_recipients) and a
dojo's (campaigns.dojo_views.dojo_mail_recipients); each checks access
first and says what it shows: the organisation sees addresses, a dojo's
champion only names (DATA_MODEL_MAILING.md §25, decision 10)."""

from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _

from accounts.models import User
from campaigns import services as campaigns

PAGE_SIZE = 50
MATCHES = 10
MIN_SEARCH = 2


def _search(accounts, text, with_email):
    query = Q()
    for word in text.split():
        part = Q(first_name__icontains=word) | Q(last_name__icontains=word) | Q(display_name__icontains=word)
        if with_email:
            part |= Q(email__icontains=word) | Q(username__icontains=word)
        query &= part
    return accounts.filter(query)


def recipients_page(request, campaign, *, template, context, show_email, can_edit, url):
    """GET: the list; POST (`can_edit` only): `add` or `remove` one account
    (`user`), then back to the same list. `url` is this page's own URL."""
    can_edit = can_edit and campaign.is_editable
    if request.method == "POST":
        if not can_edit:
            return redirect(url)
        user = get_object_or_404(User, pk=request.POST.get("user") or 0)
        name = user.get_full_name() or user.get_username()
        try:
            if request.POST.get("action") == "add":
                campaigns.add_recipient(campaign, user, request.user)
                messages.success(request, _("%(name)s is on the list.") % {"name": name})
            else:
                campaigns.remove_recipient(campaign, user, request.user)
                messages.success(request, _("%(name)s won't get it.") % {"name": name})
        except campaigns.CampaignError as error:
            messages.error(request, str(error))
        keep = {key: request.POST[key] for key in ("q", "page", "find") if request.POST.get(key)}
        return redirect(f"{url}?{urlencode(keep)}" if keep else url)

    q = request.GET.get("q", "").strip()
    find = request.GET.get("find", "").strip()
    reached = campaigns.audience(campaign)
    total = reached.count()
    listed = _search(reached, q, show_email) if q else reached
    page = Paginator(listed.order_by("first_name", "last_name", "pk"), PAGE_SIZE).get_page(request.GET.get("page"))

    matches = None
    if can_edit and len(find) >= MIN_SEARCH:
        pool = campaigns.addable(campaign).exclude(pk__in=reached.values("pk"))
        matches = list(_search(pool, find, show_email).order_by("first_name", "last_name", "pk")[:MATCHES])
    elif find:
        matches = []

    return render(
        request,
        template,
        {
            **context,
            "campaign": campaign,
            "page": page,
            "total": total,
            "q": q,
            "find": find,
            "find_too_short": bool(find) and len(find) < MIN_SEARCH,
            "matches": matches,
            "added_ids": campaigns.added_ids(campaign),
            "held_back": list(campaigns.held_back(campaign).order_by("first_name", "last_name", "pk")),
            "removed": list(campaigns.removed(campaign).order_by("first_name", "last_name", "pk")),
            "show_email": show_email,
            "can_edit": can_edit,
            "recipients_url": url,
        },
    )
