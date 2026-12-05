"""Family sign-up: an adult account and its children in one go, self-service.
Also register_individual: the same self-service sign-up for an adult with no
children, who still wants an account to apply to start a dojo or volunteer.

Either way the account starts inactive, until the link mailed to its address
is opened (accounts/activation.py, DATA_MODEL.md §33): activate_account for
an account on a password, its first login link for one on a link."""

from urllib.parse import urlencode

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.utils.translation import gettext as _

from mailing.categories import MailCategory
from mailing.models import ConsentEvent
from mailing.preferences import set_preference

from .. import activation
from ..consent import consent_fields
from ..forms import (
    ChildRowsFormSet,
    RegisterGuardianForm,
    RegisterIndividualForm,
)
from ..models import Guardianship, User
from ..provisioning import unique_username
from .common import _site_language


def register(request):
    return render(request, "accounts/register.html")


def _signup_next(request):
    """The page to return to once the account is made: wherever sent the
    visitor to sign up first — an event's sign-up page (event_signup.html's
    login wall), register_dojo or register_helper (the register.html
    chooser's cards link through with ?next=). Never an open redirect."""
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    return next_url if url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}) else ""


def _create_ninjas(parent, children, consent=False):
    for child_form in children.forms:
        Guardianship.objects.create(guardian=parent, ninja=child_form.save(), **consent_fields(consent))


def _new_account(request, form):
    """The account a sign-up form describes, not saved yet and waiting for
    its address to be confirmed."""
    first_name, _sep, last_name = form.cleaned_data["name"].partition(" ")
    account = User(
        username=unique_username(slugify(form.cleaned_data["name"])),
        email=form.cleaned_data["email"],
        first_name=first_name,
        last_name=last_name,
        phone=form.cleaned_data["phone"],
        postal_code=form.cleaned_data["postal_code"],
        preferred_language=form.cleaned_data["preferred_language"] or _site_language(request),
    )
    if form.uses_link:
        account.login_method = User.LOGIN_LINK
        account.set_unusable_password()
    else:
        account.set_password(form.cleaned_data["password"])
    activation.make_pending(account)
    return account


def _check_inbox(request, account, next_url):
    """Mail the link that confirms the address, and say so. It carries `next`
    along, so it still lands where they meant to go."""
    activation.send_activation(account, next_url=next_url or None, throttle=True)
    return render(
        request,
        "accounts/register_check_inbox.html",
        {"email": account.email, "valid_days": activation.VALID_DAYS, "uses_link": account.uses_login_link},
    )


def register_guardian(request):
    """Family sign-up for someone without an account. Already logged in?
    Any adult account can add its children from the account page, so
    there's nothing to register."""
    if request.user.is_authenticated:
        return redirect("account_home")

    next_url = _signup_next(request)
    if request.method == "POST":
        form = RegisterGuardianForm(request.POST)
        children = ChildRowsFormSet(request.POST)
        if all([form.is_valid(), children.is_valid()]):
            parent = _new_account(request, form)
            # A child never exists without a guardian: all or nothing.
            with transaction.atomic():
                activation.discard_pending_with(parent.email)
                parent.save()
                _create_ninjas(parent, children, consent=form.cleaned_data["child_data_mail"])
                if form.cleaned_data["newsletter"]:
                    set_preference(parent, MailCategory.NEWSLETTER, True, ConsentEvent.SIGNUP)
            return _check_inbox(request, parent, next_url)
    else:
        form = RegisterGuardianForm(initial={"preferred_language": _site_language(request)})
        children = ChildRowsFormSet()

    return render(request, "accounts/register_guardian.html", {"form": form, "children": children, "next": next_url})


def register_individual(request):
    """Self-service sign-up for an adult with no children of their own
    (accounts/register.html's "Start a new dojo" / "Become a mentor or
    volunteer" cards, for a visitor who isn't logged in yet): the same
    account-level details as family sign-up, minus the children. Already
    logged in? Nothing to register — there's one account per person."""
    if request.user.is_authenticated:
        return redirect("account_home")

    next_url = _signup_next(request)
    if request.method == "POST":
        form = RegisterIndividualForm(request.POST)
        if form.is_valid():
            account = _new_account(request, form)
            with transaction.atomic():
                activation.discard_pending_with(account.email)
                account.save()
                if form.cleaned_data["newsletter"]:
                    set_preference(account, MailCategory.NEWSLETTER, True, ConsentEvent.SIGNUP)
            return _check_inbox(request, account, next_url)
    else:
        form = RegisterIndividualForm(initial={"preferred_language": _site_language(request)})

    return render(request, "accounts/register_individual.html", {"form": form, "next": next_url})


def activate_account(request, uidb64, token):
    """The link in the `account_activation` mail (accounts/activation.py):
    GET asks (a mail scanner that follows the link activates nothing), POST
    confirms the address and sends the person to log in, the only way in,
    with `next` kept. An account on a login link never comes here: its first
    login link does both."""
    account = activation.user_from_link(uidb64, token)
    next_url = _signup_next(request)
    if account is not None and request.method == "POST":
        activation.activate(account)
        messages.success(request, _("Your email address is confirmed. You can log in now."))
        login_url = reverse("login")
        return redirect(f"{login_url}?{urlencode({'next': next_url})}" if next_url else login_url)
    return render(request, "accounts/activate_account.html", {"account": account, "next": next_url})
