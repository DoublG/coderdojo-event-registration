"""The management area's landing (/manage/, DATA_MODEL.md §20): one entry
point for the organisation's dashboard and the dojos' admin areas, reached
from the nav's one *Manage* link. Each page behind it keeps its own access
check (accounts.organisation, dojos.access).

For the Organisation context it's the organisation's overview
(pages.organisation_overview, DATA_MODEL.md §35): the figures, what needs
attention in the areas the account opens, and quick links to them."""

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render

from accounts.manage_nav import request_manage_contexts, require_organisation_context
from accounts.organisation import Area
from accounts.sign_in import meets_requirement

from . import organisation_overview

# Each organisation area's main page (accounts.organisation.Area), the first link of its sidebar group.
AREA_LANDINGS = {
    Area.DOJOS: "manage_dojo_list",
    Area.COMMUNICATION: "manage_campaign_list",
    Area.VOLUNTEERS: "manage_check_list",
    Area.PUBLIC_SITE: "manage_promotion_list",
    Area.NINJAS: "manage_badge_list",
    Area.REPORTS: "manage_report_list",
    Area.PRIVACY: "manage_privacy",
    Area.SECURITY: "manage_security",
    Area.PEOPLE: "manage_people",
    Area.AUDIT_LOG: "manage_audit_log",
}


@login_required
def manage_home(request):
    """The organisation's overview for anyone with the Organisation
    context (an area or an organisation role, the board too), else the
    dashboard of the first dojo it manages; a 404 for anyone with neither
    (same no-leak reasoning as dojos.access), or whose login is below the
    organisation's sign-in policy."""
    contexts = request_manage_contexts(request)
    if not contexts.any or not meets_requirement(request):
        raise Http404
    if contexts.organisation:
        require_organisation_context(request)  # the navigation is cached: ask the database
        return render(
            request,
            "pages/manage_overview.html",
            {
                "active": "overview",
                "figures": organisation_overview.figures(),
                "attention": organisation_overview.attention(request.user),
                "upcoming_days": organisation_overview.UPCOMING_DAYS,
            },
        )
    return redirect("dojo_dashboard", dojo_id=contexts.first_dojo.id)
