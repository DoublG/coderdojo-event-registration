from django import forms
from django.conf import settings
from django.utils.functional import lazy
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from content import cache as content_cache
from content.models import Announcement
from core.content_languages import (
    add_translation_fields,
    bound_translation_groups,
    clean_languages,
    optional_copy,
    save_translation_fields,
    translation_field_name,
)
from core.forms import ActiveFilter, SearchFiltersMixin
from core.image_library import library_filename, use_library_image
from core.uploads import with_upload_help
from events.models import Badge, Belt

from .models import Dojo, DojoLocation
from .template_icons import TEMPLATE_ICONS

NO_TEMPLATE_ICON = ""


class DojoProfileForm(forms.ModelForm):
    """Everything a dojo owner can edit on their own dojo's public profile
    (dojos/dojo_detail.html) — see dojos.views.dojo_manage. Deliberately
    excludes owner/location/province: location is derived from address via
    geocoding on save (see dojo_manage), province from location (see
    geo.geocoding.find_province), and owner is never self-service.

    dojo_manage always calls save(commit=False) itself (it still has its
    own dojo.save() to do afterwards, once the address/geocoding fields
    are settled) — save() below still works with that: the template_icon
    link just sets a pending value on the instance's `icon` field, same as
    any other field, for whichever save() call actually commits it."""

    # Not a model field — a shortcut that, on save(), points `icon` at one
    # of the standard dojo icons (core.image_library, no copy made) instead
    # of requiring an upload. An uploaded file (see save()) always wins
    # over this if both are somehow submitted at once.
    template_icon = forms.ChoiceField(
        required=False,
        choices=[(NO_TEMPLATE_ICON, _("No template — I'll upload my own below"))] + TEMPLATE_ICONS,
        widget=forms.RadioSelect,
    )

    # The dojo's languages (Dojo.languages): the ones its sessions are given
    # in and its texts are written in; the main one comes first.
    languages = forms.MultipleChoiceField(
        label=_("Languages"),
        choices=settings.LANGUAGES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    main_language = forms.ChoiceField(
        label=_("Main language"),
        choices=settings.LANGUAGES,
        required=False,
        help_text=_(
            "The fields below are in this language. Other languages get their own section at the bottom once saved."
        ),
    )

    TRANSLATION_LABELS = {
        "tagline": _("Tagline"),
        "description": _("Description"),
        "schedule_description": _("Meets"),
        "visit_notes": _("Extra info"),
    }

    class Meta:
        model = Dojo
        fields = [
            "name",
            "icon",
            "tagline",
            "description",
            "schedule_description",
            "min_age",
            "max_age",
            "email",
            "phone",
            "municipality",
            "address",
            "visit_notes",
            "waitlist_mode",
            "pathways",
        ]
        labels = {
            "name": _("Name"),
            "icon": _("…or upload your own"),
            "tagline": _("Tagline"),
            "description": _("Description"),
            "schedule_description": _("Meets"),
            "min_age": _("Minimum age"),
            "max_age": _("Maximum age"),
            "email": _("Email"),
            "phone": _("Phone"),
            "municipality": _("Municipality"),
            "address": _("Address"),
            "visit_notes": _("Extra info"),
            "pathways": _("Pathways your dojo provides"),
            "waitlist_mode": _("When a place frees up on a full session"),
        }
        # Every shown help text translated; the model's own are English notes for the admin.
        help_texts = {
            "icon": with_upload_help(_("Uploading a file here overrides the template chosen above.")),
            "tagline": _("Shown right under the dojo's name. Supports basic Markdown."),
            "description": _("Shown further down the page, above the team. Supports basic Markdown."),
            "address": _(
                'Used for the "Visit us" map link and for distance search — changing it updates the map location automatically.'
            ),
            "visit_notes": _(
                "Parking, entrance, accessibility — anything extra for the Visit us section. Supports basic Markdown."
            ),
            "waitlist_mode": _(
                "Automatic: the child waiting longest gets the place at once. The team chooses: the place stays "
                "free, and you give it to a child on the session's waiting list. New sessions start with this "
                "setting; you can change it per session."
            ),
            "name": "",
            "schedule_description": "",
            "min_age": "",
            "max_age": "",
            "email": "",
            "phone": "",
            "municipality": "",
            "pathways": "",
        }
        # The input classes come from core.forms.SiteBoundField.
        widgets = {
            "pathways": forms.CheckboxSelectMultiple,
            "waitlist_mode": forms.RadioSelect,
            "name": forms.TextInput(attrs={"placeholder": _("CoderDojo Ghent")}),
            "tagline": forms.Textarea(
                attrs={"rows": 2, "placeholder": _("A short line shown right under the dojo's name.")}
            ),
            "description": forms.Textarea(
                attrs={
                    "rows": 6,
                    "placeholder": _(
                        "Shown further down the page, above the team — what makes this dojo worth joining."
                    ),
                }
            ),
            "schedule_description": forms.TextInput(attrs={"placeholder": _("e.g. Every 2nd Saturday")}),
            "min_age": forms.NumberInput(attrs={"placeholder": _("7")}),
            "max_age": forms.NumberInput(attrs={"placeholder": _("18")}),
            "email": forms.EmailInput(attrs={"placeholder": _("hello@example.org")}),
            "phone": forms.TextInput(attrs={"placeholder": _("+32 4xx xx xx xx")}),
            "address": forms.TextInput(attrs={"placeholder": _("Street, number, postcode, city")}),
            "visit_notes": forms.Textarea(
                attrs={
                    "rows": 4,
                    "placeholder": _("Parking, entrance, accessibility — anything extra for the Visit us section."),
                }
            ),
        }

    def clean_waitlist_mode(self):
        return self.cleaned_data.get("waitlist_mode") or self.instance.waitlist_mode or Dojo.AUTO

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Not sent (an older form, a script): keep the dojo's current mode.
        self.fields["waitlist_mode"].required = False
        self.fields["municipality"].queryset = self.fields["municipality"].queryset.order_by("name")
        self.fields["municipality"].empty_label = _("Not set")
        self.fields["template_icon"].initial = library_filename(self.instance.icon, "dojos") or NO_TEMPLATE_ICON
        self.fields["pathways"].label_from_instance = lambda pathway: pathway.localized("name")
        languages = self.instance.content_languages()
        self.fields["languages"].initial = languages
        self.fields["main_language"].initial = languages[0]
        # A field per text in each of the dojo's other (saved) languages.
        self.translation_groups = bound_translation_groups(
            self,
            add_translation_fields(
                self,
                self.instance,
                lambda field: optional_copy(self.fields[field], self.TRANSLATION_LABELS[field]),
            ),
        )

    def clean(self):
        cleaned_data = super().clean()
        # A post without these fields (an older form, a script) keeps the
        # dojo's languages as they are.
        main = cleaned_data.get("main_language")
        chosen = cleaned_data.get("languages") or []
        if not main:
            cleaned_data["languages"] = None
        else:
            # The main language is always one of them, and always first.
            cleaned_data["languages"] = clean_languages(
                [main] + [code for code, _name in settings.LANGUAGES if code in chosen]
            )
        return cleaned_data

    def save(self, commit=True):
        dojo = super().save(commit=False)
        save_translation_fields(self, dojo)
        if self.cleaned_data.get("languages"):
            dojo.languages = self.cleaned_data["languages"]
        template_icon = self.cleaned_data.get("template_icon")
        if template_icon and not self.files.get("icon"):
            use_library_image(dojo, "icon", "dojos", template_icon)
        if commit:
            dojo.save()
        return dojo


class DojoSearchForm(SearchFiltersMixin, forms.Form):
    filter_fields = ("location", "language", "pathway")
    # The location replaces "Use my location" (dojos.search.resolve_search_origin),
    # so dropping it drops the coordinates too.
    filter_also_removes = {"location": ("lat", "lon")}

    location = forms.CharField(
        required=False,
        label=_("Location"),
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "class": "cd-form__input body",
                "id": "dojo-location",
                "placeholder": _("Postcode or city"),
            }
        ),
    )
    # Set by the "Use my location" button via the browser Geolocation API
    # (see dojo_list.html's extra_script), bypassing the location field's
    # text geocoding entirely once present.
    lat = forms.FloatField(required=False, widget=forms.HiddenInput())
    lon = forms.FloatField(required=False, widget=forms.HiddenInput())
    # Only dojos (or sessions) given in this language (Dojo.languages).
    language = forms.ChoiceField(
        required=False,
        label=_("Language"),
        choices=[("", _("Any language"))] + list(settings.LANGUAGES),
        widget=forms.Select(attrs={"class": "cd-form__select body", "id": "dojo-language"}),
    )
    # Only dojos that provide this pathway (Dojo.pathways). Choices come
    # from the cached pathway list (content.cache); cleaned to a Pathway or None.
    pathway = forms.ChoiceField(
        required=False,
        label=_("Pathway"),
        widget=forms.Select(attrs={"class": "cd-form__select body", "id": "dojo-pathway"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pathways = {str(pathway.pk): pathway for pathway in content_cache.pathways()}
        self.fields["pathway"].choices = [("", _("All pathways"))] + sorted(
            ((pk, pathway.localized("name")) for pk, pathway in self.pathways.items()),
            key=lambda choice: choice[1].lower(),
        )

    def clean_pathway(self):
        return self.pathways.get(self.cleaned_data["pathway"])

    def active_filters(self, path):
        filters = super().active_filters(path)
        data = self.cleaned_data if self.is_valid() else {}
        if not data.get("location") and data.get("lat") is not None and data.get("lon") is not None:
            filters.insert(0, ActiveFilter(_("Location"), _("Your location"), self.url_without(path, ("lat", "lon"))))
        return filters


class EventQuestionForm(forms.Form):
    """One yes/no question on a session's sign-up (DATA_MODEL.md §29), with
    its wording in the dojo's other languages. The rules (how many, which
    sessions) are events.questions'; the view puts its QuestionError on
    `text`."""

    text = forms.CharField(
        label=_("Question"),
        max_length=200,
        help_text=_(
            "Families answer yes or no for each child they sign up. Not for health information: "
            "allergies and similar go in the child's details, which only the champion sees."
        ),
        widget=forms.TextInput(attrs={"placeholder": _("e.g. Will your child bring their own laptop?")}),
    )

    def __init__(self, *args, question, **kwargs):
        if question.pk:
            kwargs.setdefault("initial", {"text": question.text})
        super().__init__(*args, **kwargs)
        self.question = question
        self.translation_groups = bound_translation_groups(
            self,
            add_translation_fields(self, question, lambda field: optional_copy(self.fields[field], _("Question"))),
        )

    def translations(self):
        """{language: text} for the dojo's other languages."""
        return {
            language: self.cleaned_data.get(translation_field_name(language, "text"), "")
            for language in self.question.content_languages()[1:]
        }


class DojoLocationForm(forms.ModelForm):
    """A venue on the dojo's Locations page (dojos.views.locations)."""

    class Meta:
        model = DojoLocation
        fields = ["name", "address"]
        labels = {"name": _("Name"), "address": _("Address")}
        help_texts = {
            "name": _('Shown on the session, e.g. "Ghent Public Library".'),
            "address": _("Street and number, postcode, city: used to place the venue on the map."),
        }
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": _("Ghent Public Library")}),
            "address": forms.TextInput(attrs={"placeholder": _("Street and number, postcode, city")}),
        }


class DojoCreateForm(forms.ModelForm):
    """What an approved champion fills in to create a dojo (dojos.views.
    dojo_create): just enough to identify it. It starts as a draft; the rest
    of the profile is filled in on the Settings page before launching."""

    class Meta:
        model = Dojo
        fields = ["name", "address", "email"]
        labels = {"name": _("Name"), "address": _("Address"), "email": _("Email")}
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": _("e.g. CoderDojo Leuven")}),
            "address": forms.TextInput(attrs={"placeholder": _("Street and number, postcode, city")}),
            "email": forms.EmailInput(attrs={"placeholder": _("hello@yourdojo.example")}),
        }


class AnnouncementForm(forms.ModelForm):
    """One "From this dojo" update (dojos.views.dojo_updates). Dated the
    day it's posted; the team writes only the text."""

    def __init__(self, *args, dojo, **kwargs):
        kwargs.setdefault("instance", Announcement(dojo=dojo))
        super().__init__(*args, **kwargs)
        # The same update in the dojo's other languages (optional).
        self.translation_groups = bound_translation_groups(
            self,
            add_translation_fields(
                self,
                self.instance,
                lambda field: optional_copy(self.fields[field], _("Update")),
            ),
        )

    def save(self, commit=True):
        announcement = super().save(commit=False)
        save_translation_fields(self, announcement)
        if commit:
            announcement.save()
        return announcement

    class Meta:
        model = Announcement
        fields = ["text"]
        widgets = {
            "text": forms.Textarea(
                attrs={
                    "class": "cd-form__input body",
                    "rows": 3,
                    "maxlength": 500,
                    "placeholder": _("e.g. We've moved to the bigger room from October, same time, same entrance."),
                }
            ),
        }
        labels = {"text": _("New update")}

    def clean_text(self):
        text = self.cleaned_data["text"].strip()
        if len(text) > 500:
            raise forms.ValidationError(_("Keep it short: 500 characters at most."))
        return text


# --- the Team page (dojos.views.dojo_team_manage / dojo_team_action) ---------
# The field names are what dojo_team_action reads (the Members page posts
# `ninja_id` too); the team rules themselves stay in dojos.team.


class AddMentorForm(forms.Form):
    email = forms.EmailField(
        label=_("Their account's email"),
        widget=forms.EmailInput(attrs={"placeholder": _("mentor@example.com")}),
    )


class PromoteYouthMentorForm(forms.Form):
    ninja_id = forms.ModelChoiceField(label=_("Ninja"), queryset=None, empty_label=None)

    def __init__(self, *args, candidates, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["ninja_id"].queryset = candidates
        self.fields["ninja_id"].label_from_instance = lambda ninja: ninja.full_name


class TransferChampionForm(forms.Form):
    membership_id = forms.ModelChoiceField(label=_("New champion"), queryset=None, empty_label=None)

    def __init__(self, *args, candidates, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["membership_id"].queryset = candidates
        self.fields["membership_id"].label_from_instance = lambda membership: membership.name


class TitledSelect(forms.Select):
    """A select whose options can carry a tooltip (`titles`: value → text)."""

    def __init__(self, *args, titles=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.titles = titles or {}

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        if title := self.titles.get(str(value)):
            option["attrs"]["title"] = title
        return option


def _note_placeholder(placeholder, name):
    return placeholder % {"name": name}


# lazy() once here, never per form: each lazy() call defines a new class (about
# 30 KB, freed only by a full garbage collection), and there are two of these
# forms per child on the attendance list (MEMORY_PROFILE.md).
note_placeholder_lazy = lazy(_note_placeholder, str)


class AwardForm(forms.Form):
    """An attendance row's "Award belt" / "Award badge" form. The select
    offers what the ninja can still get, but any belt or badge is accepted
    here: events.awards decides, and the view puts its error on the field
    (a page left open can offer one that's no longer allowed)."""

    field = None  # "belt" or "badge"
    note_placeholder = None
    note = forms.CharField(label=_("Note (optional)"), required=False, max_length=300)

    def __init__(self, *args, registration, offered, **kwargs):
        kwargs.setdefault("auto_id", f"{self.field}-{registration.pk}-%s")
        super().__init__(*args, **kwargs)
        self.order_fields([self.field, "note"])
        field = self.fields[self.field]
        field.queryset = field.queryset.model.objects.all()
        field.label_from_instance = lambda award: award.localized("name")
        self.offer(offered)
        self.fields["note"].widget.attrs["placeholder"] = note_placeholder_lazy(
            self.note_placeholder, registration.ninja.name
        )

    def offer(self, offered):
        """What the select shows (the queryset still accepts any)."""
        self.offered = list(offered)
        self.fields[self.field].widget.choices = [(award.pk, award.localized("name")) for award in self.offered]


class AddChildToSessionForm(forms.Form):
    """The attendance list's "Add a child": `candidates` are the children
    whose home dojo is this dojo without a place at the session yet
    (`waiting`: the ids of those on its waiting list).
    events.registrations.add_by_team decides; the view puts its error on
    the field."""

    ninja = forms.ModelChoiceField(
        label=_("Child"),
        queryset=None,
        empty_label=_("Pick a child"),
        error_messages={"required": _("Pick a child to add."), "invalid_choice": _("Pick a child to add.")},
    )

    def __init__(self, *args, event, candidates, waiting=(), **kwargs):
        kwargs.setdefault("auto_id", f"add-child-{event.pk}-%s")
        super().__init__(*args, **kwargs)
        waiting = set(waiting)
        field = self.fields["ninja"]
        field.queryset = candidates
        field.label_from_instance = lambda ninja: (
            gettext("%(name)s (on the waiting list)") % {"name": ninja.full_name}
            if ninja.pk in waiting
            else ninja.full_name
        )


class AwardBeltForm(AwardForm):
    field = "belt"
    note_placeholder = _("What %(name)s showed")
    belt = forms.ModelChoiceField(
        label=_("Belt"),
        queryset=Belt.objects.none(),
        empty_label=None,
        error_messages={"required": _("Pick a belt to award."), "invalid_choice": _("Pick a belt to award.")},
    )


class AwardBadgeForm(AwardForm):
    field = "badge"
    note_placeholder = _("What %(name)s did")
    badge = forms.ModelChoiceField(
        label=_("Badge"),
        queryset=Badge.objects.none(),
        empty_label=None,
        widget=TitledSelect,
        error_messages={"required": _("Pick a badge to award."), "invalid_choice": _("Pick a badge to award.")},
    )

    def offer(self, offered):
        super().offer(offered)
        self.fields["badge"].widget.titles = {
            str(badge.pk): badge.localized("criteria") for badge in self.offered if badge.criteria
        }


class RemoveRegistrationForm(forms.Form):
    """Confirms removing a child's place or waiting-list spot for the family
    (dojos.views.registrations.dojo_event_registration_remove)."""

    tell_family = forms.BooleanField(
        label=_("Mail the family that the place is cancelled"),
        help_text=_("They can sign up again on the session's page while registrations are open."),
        required=False,
        initial=True,
    )
