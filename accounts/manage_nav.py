"""The management area's contexts (DATA_MODEL.md §20): what an account can
manage, for the switcher at the top of the shared sidebar
(core/_manage_shell.html) and for /manage/'s landing.

Only the navigation is shared. Who may open what stays with the existing
rules: each group of the organisation's pages needs its area
(accounts.organisation.require_area, DATA_MODEL.md §23: the `admin` role
opens all but Volunteers, the `reviewer` role Volunteers), and a dojo, an
organisation dojo included, an active champion/mentor membership and a
valid background check (dojos.access). So an organisation member without
a background check gets the Organisation context only, and no dojos at all.
The one way in without a team place is temporary access (dojos.temporary_access,
DATA_MODEL.md §34), which also needs a valid check: its dojos are a group of
their own in the switcher.
"""

from dataclasses import dataclass, field

from django.utils.translation import gettext_lazy as _

from dojos.access import accessible_dojos
from dojos.temporary_access import temporary_dojos

from .admin_access import may_ask
from .models import OrganisationRole, User
from .organisation import areas_of


@dataclass
class ManageContexts:
    areas: list = field(default_factory=list)  # the organisation dashboard's areas it may open (Area, §23)
    organisation_roles: set = field(default_factory=set)  # its OrganisationRole roles, for the sidebar's label
    admin_access: bool = False  # may ask for the Django admin (any organisation role, accounts.admin_access)
    organisation_dojos: list = field(default_factory=list)  # organisation dojos on whose team the account is
    dojos: list = field(default_factory=list)  # regular dojos on whose team the account is
    # Dojos it has open temporary access to and isn't on the team of (dojos.temporary_access, §34).
    temporary_dojos: list = field(default_factory=list)

    @property
    def organisation(self):
        """The Organisation context opens for any area, or for an
        organisation role (to ask for the Django admin, §23); its sidebar
        shows each group only to an account that may open its area."""
        return bool(self.areas) or self.admin_access

    @property
    def can(self):
        """{area: True} for the areas it may open, for templates:
        `{% if contexts.can.communication %}`."""
        return dict.fromkeys(self.areas, True)

    @property
    def organisation_role_label(self):
        """What the Organisation context's sidebar footer calls the account."""
        if OrganisationRole.ADMIN in self.organisation_roles:
            return _("Organisation admin")
        if OrganisationRole.REVIEWER in self.organisation_roles:
            return _("Background-check reviewer")
        if OrganisationRole.BOARD in self.organisation_roles:
            return _("Board member")
        return _("Organisation")

    @property
    def count(self):
        return int(self.organisation) + len(self.organisation_dojos) + len(self.dojos) + len(self.temporary_dojos)

    @property
    def any(self):
        return self.count > 0

    @property
    def first_dojo(self):
        return (self.dojos or self.organisation_dojos or [None])[0]


def manage_contexts(user):
    """Everything `user` can manage, by group. Worked out from the same
    helpers the views check, so the switcher never offers a page that would
    404."""
    if not user.is_authenticated:
        return ManageContexts()
    dojos = list(accessible_dojos(user))
    return ManageContexts(
        areas=areas_of(user),
        organisation_roles=set(user.organisation_roles.values_list("role", flat=True)),
        admin_access=may_ask(user),
        organisation_dojos=[d for d in dojos if d.is_organisation],
        dojos=[d for d in dojos if not d.is_organisation],
        temporary_dojos=[d for d in temporary_dojos(user) if d not in dojos],
    )


def request_manage_contexts(request):
    """manage_contexts for the request's account, for the navigation only
    (the switcher, the Organisation sidebar, /manage/'s landing): built from
    accounts.navigation, which is cached per account, once per request.
    Never decide access with it: require_organisation_context and the
    pages' own checks ask the database."""
    from .navigation import for_request

    if not hasattr(request, "_manage_contexts"):
        user = request.user
        navigation = for_request(request)
        request._manage_contexts = ManageContexts(
            areas=list(navigation.areas),
            organisation_roles=set(navigation.organisation_roles),
            admin_access=user.is_authenticated
            and user.account_type == User.ADULT
            and bool(navigation.organisation_roles),
            organisation_dojos=[d for d in navigation.dojos if d.is_organisation],
            dojos=[d for d in navigation.dojos if not d.is_organisation],
            temporary_dojos=list(navigation.temporary_dojos),
        )
    return request._manage_contexts


def require_organisation_context(request):
    """For pages every organisation member may open whatever their areas
    (the notification bell, the Django admin access page): 404 without the
    Organisation context, or below the sign-in policy."""
    from django.http import Http404

    from .sign_in import meets_requirement

    user = request.user
    if not (areas_of(user) or may_ask(user)) or not meets_requirement(request):
        raise Http404
