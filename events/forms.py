from datetime import datetime
from pathlib import Path

from django import forms
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from content import cache as content_cache
from core.content_languages import (
    add_translation_fields,
    bound_translation_groups,
    optional_copy,
    save_translation_fields,
)
from core.forms import SearchFiltersMixin
from core.image_library import LIBRARY_DIRS, library_filename, use_library_image
from core.uploads import with_upload_help
from dojos.models import Dojo, DojoMembership
from geo.widgets import PointPickerWidget
from pathways.models import Pathway

from . import notices, services, session_team
from .models import Badge, Event, SessionNotice, TeamInvitation
from .template_images import TEMPLATE_IMAGES

DATE_ANY = ""
DATE_WEEK = "week"
DATE_MONTH = "month"

AGE_ANY = ""
AGE_RANGES = {
    "7-9": (7, 9),
    "10-13": (10, 13),
    "14-18": (14, 18),
}


DOJO_ORGANISATION = "organisation"


class EventSearchForm(SearchFiltersMixin, forms.Form):
    filter_fields = ("location", "dojo", "date", "age", "language", "pathway")

    # A public dojo's id, or DOJO_ORGANISATION for the events of every
    # organisation dojo (Dojo.kind, DATA_MODEL.md §12), which are never
    # listed one by one. Cleaned to a Dojo, DOJO_ORGANISATION or None.
    dojo = forms.ChoiceField(
        required=False,
        label=_("Dojo"),
        widget=forms.Select(attrs={"class": "cd-form__select body", "id": "ep-dojo"}),
    )
    location = forms.CharField(
        required=False,
        label=_("Location"),
        max_length=200,
        widget=forms.TextInput(
            attrs={"class": "cd-form__input body", "id": "ep-location", "placeholder": _("Postcode or city")}
        ),
    )
    date = forms.ChoiceField(
        required=False,
        label=_("Date"),
        choices=[(DATE_ANY, _("Any date")), (DATE_WEEK, _("This week")), (DATE_MONTH, _("This month"))],
        widget=forms.Select(attrs={"class": "cd-form__select body", "id": "ep-date"}),
    )
    # Only dojos (or sessions) given in this language (Dojo.languages).
    language = forms.ChoiceField(
        required=False,
        label=_("Language"),
        choices=[("", _("Any language"))] + list(settings.LANGUAGES),
        widget=forms.Select(attrs={"class": "cd-form__select body", "id": "ep-language"}),
    )
    age = forms.ChoiceField(
        required=False,
        label=_("Age"),
        choices=[(AGE_ANY, _("All ages"))] + [(key, key.replace("-", "–")) for key in AGE_RANGES],
        widget=forms.Select(attrs={"class": "cd-form__select body", "id": "ep-age"}),
    )
    # Only sessions that cover this pathway (Event.pathways). Choices come
    # from the cached pathway list (content.cache), so the page stays at one
    # query; cleaned to a Pathway or None.
    pathway = forms.ChoiceField(
        required=False,
        label=_("Pathway"),
        widget=forms.Select(attrs={"class": "cd-form__select body", "id": "ep-pathway"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pathways = {str(pathway.pk): pathway for pathway in content_cache.pathways()}
        self.fields["pathway"].choices = [("", _("All pathways"))] + sorted(
            ((pk, pathway.localized("name")) for pk, pathway in self.pathways.items()),
            key=lambda choice: choice[1].lower(),
        )
        self.fields["dojo"].choices = [
            ("", _("All dojos")),
            (DOJO_ORGANISATION, self.organisation_label()),
        ] + [(dojo.pk, str(dojo)) for dojo in Dojo.objects.public().order_by("name")]

    @staticmethod
    def organisation_label():
        return _("%(name)s (organisation)") % {"name": settings.ORGANISATION_CONTACT["name"]}

    def clean_dojo(self):
        value = self.cleaned_data["dojo"]
        if value == DOJO_ORGANISATION:
            return value
        # The choices already limit it to a public dojo.
        return Dojo.objects.public().filter(pk=value).first() if value else None

    def clean_pathway(self):
        return self.pathways.get(self.cleaned_data["pathway"])

    def filter_value(self, name, raw):
        if name == "dojo":
            # The dojo's name alone (the select also names its municipality).
            dojo = self.cleaned_data["dojo"]
            return self.organisation_label() if dojo == DOJO_ORGANISATION else dojo.name
        return super().filter_value(name, raw)


# Belgium's own date/time notation — day before month, 24-hour clock — used
# for EventForm's date/start_time/end_time fields regardless of the
# visitor's own browser/OS locale (a native <input type="date"> or
# type="time" can't be forced to a fixed display order or to 24 hours, so these
# are plain text fields instead). The widgets carry the format too, so an
# existing event's values are shown the way the fields read them back.
BELGIAN_DATE_FORMAT = "%d/%m/%Y"
BELGIAN_TIME_FORMAT = "%H:%M"
BELGIAN_DATETIME_FORMAT = "%d/%m/%Y %H:%M"

NO_TEMPLATE_IMAGE = ""


def _team_label(membership, answer):
    """A team checkbox's label: "Name (Role)", and where their invitation stands."""
    label = f"{membership.name} ({membership.get_role_display()})"
    notes = {
        TeamInvitation.INVITED: gettext("invited, no answer yet"),
        TeamInvitation.DECLINED: gettext("said no"),
        "on_team": gettext("on the team"),
    }
    return f"{label}: {notes[answer]}" if answer in notes else label


class EventForm(forms.ModelForm):
    """A dojo owner creating or editing a session on their own admin
    dashboard — see dojos.views.dojo_event_create/dojo_event_detail. Status
    isn't a field here: new events always start out Draft (Event.status'
    model default), and any later change (publish, close, reopen, back to
    draft) is its own deliberate action via dojos.views.dojo_event_set_status.

    A session is always a single day: rather than two separate start/end
    *datetime* pickers (which could disagree on the date), this form has
    one date field plus separate start/end *time* fields, both applied to
    that same date in save() — spanning midnight simply isn't
    representable through this form."""

    event_date = forms.DateField(
        label=_("Date"),
        input_formats=[BELGIAN_DATE_FORMAT],
        widget=forms.DateInput(
            attrs={"placeholder": _("dd/mm/yyyy"), "inputmode": "numeric"},
            format=BELGIAN_DATE_FORMAT,
        ),
    )
    start_time = forms.TimeField(
        label=_("Starts"),
        input_formats=[BELGIAN_TIME_FORMAT],
        widget=forms.TimeInput(
            attrs={"placeholder": _("HH:MM")},
            format=BELGIAN_TIME_FORMAT,
        ),
    )
    end_time = forms.TimeField(
        label=_("Ends"),
        input_formats=[BELGIAN_TIME_FORMAT],
        widget=forms.TimeInput(
            attrs={"placeholder": _("HH:MM")},
            format=BELGIAN_TIME_FORMAT,
        ),
    )
    registration_opens_at = forms.DateTimeField(
        required=False,
        label=_("Registrations open"),
        input_formats=[BELGIAN_DATETIME_FORMAT],
        widget=forms.DateTimeInput(
            attrs={"placeholder": _("dd/mm/yyyy HH:MM"), "inputmode": "numeric"},
            format=BELGIAN_DATETIME_FORMAT,
        ),
        help_text=_("Optional. Before this moment families can't sign up. Blank: as soon as the session is open."),
    )
    registration_closes_at = forms.DateTimeField(
        required=False,
        label=_("Registrations close"),
        input_formats=[BELGIAN_DATETIME_FORMAT],
        widget=forms.DateTimeInput(
            attrs={"placeholder": _("dd/mm/yyyy HH:MM"), "inputmode": "numeric"},
            format=BELGIAN_DATETIME_FORMAT,
        ),
        help_text=_("Optional. From this moment families can't sign up any more. Blank: only the status closes them."),
    )
    # Not a model field — a shortcut that, on save(), points `image` at one
    # of the standard event banners (core.image_library, no copy made)
    # instead of requiring an upload. An uploaded file (see save()) always
    # wins over this if both are somehow submitted at once.
    template_image = forms.ChoiceField(
        required=False,
        choices=[(NO_TEMPLATE_IMAGE, _("No template — I'll upload my own below"))] + TEMPLATE_IMAGES,
        widget=forms.RadioSelect,
    )

    # Who runs the session: picking someone invites them (events.session_team),
    # so it isn't the model's `team` (only a yes puts someone there).
    team = forms.ModelMultipleChoiceField(
        queryset=DojoMembership.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label=_("Team for this session"),
    )

    class Meta:
        model = Event
        fields = [
            "name",
            "places",
            "waitlist_mode",
            "registration_opens_at",
            "registration_closes_at",
            "external_registration_url",
            "venue_name",
            "location",
            "image",
            "description",
            "min_age",
            "max_age",
            "audience",
            "pathways",
        ]
        labels = {
            "name": _("Name"),
            "places": _("Places"),
            "waitlist_mode": _("When a place frees up"),
            "external_registration_url": _("Registration on another website"),
            "venue_name": _("Venue"),
            "location": _("Place on the map"),
            "image": _("…or upload your own"),
            "description": _("Description"),
            "min_age": _("Minimum age"),
            "max_age": _("Maximum age"),
            "audience": _("Aimed at"),
            "pathways": _("Pathways this session covers"),
        }
        # Every shown help text translated; the model's own are English notes for the admin.
        help_texts = {
            "places": _("How many children can register before new sign-ups go on the waiting list."),
            "waitlist_mode": _(
                "Automatic: the child waiting longest gets the place at once. The team chooses: the place stays "
                "free, and you give it to a child on the waiting list. A new session starts with your dojo's setting."
            ),
            "external_registration_url": _(
                "Optional. When set, the event page links there instead of showing the sign-up form, and Places isn't needed."
            ),
            "venue_name": _("Leave blank to use the dojo's own address."),
            "location": _(
                "Optional. Click the map where the session is held, or drag the pin. The events search "
                "finds sessions near a place by this pin; without one, the dojo's own location counts."
            ),
            "image": with_upload_help(_("Uploading a file here overrides the template chosen above.")),
            "description": _("Supports basic Markdown."),
            "audience": _("A girls' session gets a label on the site. Anyone can still sign up."),
            "name": "",
            "min_age": "",
            "max_age": "",
            "pathways": "",
        }
        # The input classes come from core.forms.SiteBoundField.
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": _("Coding Saturday")}),
            "places": forms.NumberInput(attrs={"placeholder": _("20")}),
            "external_registration_url": forms.URLInput(attrs={"placeholder": _("https://www.coolestprojects.org/…")}),
            "venue_name": forms.TextInput(attrs={"placeholder": _('e.g. "Ghent Public Library"')}),
            "description": forms.Textarea(
                attrs={
                    "rows": 6,
                    "placeholder": _(
                        "What this session is about, what to bring — shown on the session's public page."
                    ),
                }
            ),
            "min_age": forms.NumberInput(attrs={"placeholder": _("7")}),
            "max_age": forms.NumberInput(attrs={"placeholder": _("18")}),
            "pathways": forms.CheckboxSelectMultiple,
            "waitlist_mode": forms.RadioSelect,
            "location": PointPickerWidget,
        }

    def __init__(self, *args, dojo, **kwargs):
        super().__init__(*args, **kwargs)
        # Not sent (an older form, a script): keep the model default.
        self.fields["audience"].required = False
        # A new session starts with the dojo's waiting-list mode; not sent
        # (an older form): keep the session's own, or the dojo's on a new one.
        self.fields["waitlist_mode"].choices = Event.WAITLIST_CHOICES
        self.fields["waitlist_mode"].required = False
        if not self.instance.waitlist_mode:
            self.initial["waitlist_mode"] = dojo.waitlist_mode or Event.AUTO
        # The map opens on the dojo, which it also shows: where the session
        # counts from in the events search while there's no pin.
        self.fields["location"].widget.reference = dojo.location
        self.fields["location"].widget.reference_label = _("Your dojo")
        self.fields["location"].widget.reference_empty_text = _("No pin: the dojo's own location counts.")
        # Only the organisation's own events (an organisation dojo, DATA_MODEL.md
        # §12) may take registrations on another website; for those, places
        # are optional.
        if dojo.is_organisation:
            self.fields["places"].required = False
        else:
            del self.fields["external_registration_url"]
        if dojo.is_organisation:
            del self.fields["registration_opens_at"]
            del self.fields["registration_closes_at"]
        # Who runs this session: anyone active on the dojo's team (champion,
        # mentors and youth mentors), shown as "Name (Role)" with where their
        # invitation stands; ticked = on the team or invited.
        self.fields["team"].queryset = dojo.memberships.active().select_related("user").order_by("user__first_name")
        answers = session_team.answers(self.instance) if self.instance.pk else {}
        self.fields["team"].label_from_instance = lambda m: _team_label(m, answers.get(m.pk))
        if self.instance.pk:
            self.initial["team"] = [membership.pk for membership in session_team.chosen(self.instance)]
        if not self.instance.pk or session_team.takes_invitations(self.instance):
            self.fields["team"].help_text = _(
                "Whoever you pick gets an invitation by mail, and is on the session's team once they say yes. "
                "Picking yourself puts you on it straight away."
            )
        else:
            self.fields["team"].help_text = _("Who ran this session.")
        # A new session pre-selects the pathways its dojo provides; the team
        # can still pick any pathway for this particular session.
        self.fields["pathways"].queryset = Pathway.objects.order_by("name")
        self.fields["pathways"].label_from_instance = lambda pathway: pathway.localized("name")
        if not self.instance.pk:
            self.fields["pathways"].initial = list(dojo.pathways.values_list("pk", flat=True))
        self.fields["template_image"].initial = library_filename(self.instance.image, "events") or NO_TEMPLATE_IMAGE
        if self.instance.pk:
            self.fields["event_date"].initial = self.instance.start_time.date()
            self.fields["start_time"].initial = self.instance.start_time.time()
            self.fields["end_time"].initial = self.instance.end_time.time()
        # The session's name and description in the dojo's other languages.
        labels = {"name": _("Name"), "description": _("Description")}
        self.translation_groups = bound_translation_groups(
            self,
            add_translation_fields(
                self,
                self.instance,
                lambda field: optional_copy(self.fields[field], labels[field]),
            ),
        )

    def clean_audience(self):
        return self.cleaned_data.get("audience") or Event.EVERYONE

    def clean_waitlist_mode(self):
        return (
            self.cleaned_data.get("waitlist_mode") or self.instance.waitlist_mode or self.initial.get("waitlist_mode")
        )

    def clean(self):
        cleaned_data = super().clean()
        # The rules every session meets, on the site and through the API.
        problems = services.session_problems(
            start=cleaned_data.get("start_time"),
            end=cleaned_data.get("end_time"),
            places=cleaned_data.get("places"),
            min_age=cleaned_data.get("min_age"),
            max_age=cleaned_data.get("max_age"),
            registers_externally=bool(cleaned_data.get("external_registration_url")),
            registration_opens_at=cleaned_data.get("registration_opens_at"),
            registration_closes_at=cleaned_data.get("registration_closes_at"),
        )
        for field, message in problems.items():
            self.add_error(field, message)
        if "places" not in self.errors and cleaned_data.get("places") is None:
            if cleaned_data.get("external_registration_url"):
                cleaned_data["places"] = 0
            else:
                self.add_error("places", _("This field is required."))
        return cleaned_data

    def save(self, commit=True):
        event = super().save(commit=False)
        event_date = self.cleaned_data["event_date"]
        event.start_time = timezone.make_aware(datetime.combine(event_date, self.cleaned_data["start_time"]))
        event.end_time = timezone.make_aware(datetime.combine(event_date, self.cleaned_data["end_time"]))

        template_image = self.cleaned_data.get("template_image")
        if template_image and not self.files.get("image"):
            use_library_image(event, "image", "events", template_image)
        save_translation_fields(self, event)

        if commit:
            event.save()
            self.save_m2m()
        return event


class SessionNoticeForm(forms.ModelForm):
    """Writing a notice to a session's families (DATA_MODEL_NOTICES.md): a
    prepared mail about the venue, the times or the places, or a message of
    the team's own, to the families with a place, on the waiting list or
    both. The values from before the change show under the picked kind
    (CSS alone, :has), prefilled from the save that offered the notice, or
    from the session as it is. events.notices decides whether it can go."""

    kind = forms.ChoiceField(label=_("What it's about"), widget=forms.RadioSelect)
    audience = forms.ChoiceField(
        label=_("Who gets it"), widget=forms.RadioSelect, choices=SessionNotice.AUDIENCE_CHOICES
    )
    old_venue = forms.CharField(
        label=_("Venue before"),
        required=False,
        max_length=200,
        help_text=_("Leave it empty if the session had no venue of its own."),
    )
    old_date = forms.DateField(
        label=_("Date before"),
        required=False,
        input_formats=[BELGIAN_DATE_FORMAT],
        widget=forms.DateInput(
            attrs={"placeholder": _("dd/mm/yyyy"), "inputmode": "numeric"}, format=BELGIAN_DATE_FORMAT
        ),
    )
    old_start = forms.TimeField(
        label=_("Started before"),
        required=False,
        input_formats=[BELGIAN_TIME_FORMAT],
        widget=forms.TimeInput(attrs={"placeholder": _("HH:MM")}, format=BELGIAN_TIME_FORMAT),
    )
    old_end = forms.TimeField(
        label=_("Ended before"),
        required=False,
        input_formats=[BELGIAN_TIME_FORMAT],
        widget=forms.TimeInput(attrs={"placeholder": _("HH:MM")}, format=BELGIAN_TIME_FORMAT),
    )
    old_places = forms.IntegerField(label=_("Places before"), required=False, min_value=0)

    KIND_FIELDS = {
        SessionNotice.VENUE_CHANGED: ("old_venue",),
        SessionNotice.TIME_CHANGED: ("old_date", "old_start", "old_end"),
        SessionNotice.PLACES_CHANGED: ("old_places",),
        SessionNotice.MESSAGE: ("subject",),
    }

    class Meta:
        model = SessionNotice
        fields = ["subject", "message"]
        labels = {"subject": _("Subject"), "message": _("Your text")}
        help_texts = {
            "subject": _("The session's name goes in front of it."),
            "message": _(
                "With a prepared mail, an optional note from the team under it; with a message of your own, "
                "the whole message. Plain text: links work, there's no layout."
            ),
        }
        widgets = {"message": forms.Textarea(attrs={"rows": 8})}

    def __init__(self, *args, event, before=None, **kwargs):
        self.event = event
        kwargs.setdefault("instance", SessionNotice(event=event))
        before = before or notices.snapshot(event)
        start = timezone.localtime(datetime.fromisoformat(before["start_time"]))
        end = timezone.localtime(datetime.fromisoformat(before["end_time"]))
        initial = kwargs.setdefault("initial", {})
        initial.setdefault("audience", SessionNotice.BOTH)
        initial.setdefault("old_venue", before["venue"])
        initial.setdefault("old_date", start.date())
        initial.setdefault("old_start", start.time())
        initial.setdefault("old_end", end.time())
        initial.setdefault("old_places", before["places"])
        super().__init__(*args, **kwargs)
        kinds = dict(SessionNotice.KIND_CHOICES)
        self.fields["kind"].choices = [(kind, kinds[kind]) for kind in notices.COMPOSE_KINDS]
        self.fields["message"].max_length = settings.SESSION_NOTICE_MAX_LENGTH
        self.fields["message"].widget.attrs["maxlength"] = settings.SESSION_NOTICE_MAX_LENGTH
        labels = {"subject": _("Subject"), "message": _("Your text")}
        self.translation_groups = bound_translation_groups(
            self,
            add_translation_fields(
                self, self.instance, lambda field: optional_copy(self.fields[field], labels[field])
            ),
        )

    def kind_options(self):
        """Per kind: its radio value, label, whether it's picked, and the fields shown under it."""
        picked = str(self["kind"].value() or "")
        return [
            {
                "key": key,
                "label": label,
                "checked": key == picked,
                "fields": [self[name] for name in self.KIND_FIELDS[key] if name != "subject"],
            }
            for key, label in self.fields["kind"].choices
        ]

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get("kind")
        required = {
            SessionNotice.TIME_CHANGED: ("old_date", "old_start", "old_end"),
            SessionNotice.PLACES_CHANGED: ("old_places",),
            SessionNotice.MESSAGE: ("subject", "message"),
        }.get(kind, ())
        for name in required:
            if name not in self.errors and cleaned.get(name) in (None, ""):
                self.add_error(name, _("This field is required."))
        if kind == SessionNotice.TIME_CHANGED and not self.errors:
            if cleaned["old_end"] <= cleaned["old_start"]:
                self.add_error("old_end", _("End time must be after the start time."))
        return cleaned

    def before(self):
        """The values from before the change, as events.notices.snapshot has them."""
        cleaned = self.cleaned_data
        before = {"venue": cleaned.get("old_venue") or "", "places": cleaned.get("old_places")}
        if cleaned.get("old_date") and cleaned.get("old_start") and cleaned.get("old_end"):
            day = cleaned["old_date"]
            before["start_time"] = timezone.make_aware(datetime.combine(day, cleaned["old_start"])).isoformat()
            before["end_time"] = timezone.make_aware(datetime.combine(day, cleaned["old_end"])).isoformat()
        return before

    def build_notice(self, sent_by):
        """The notice, not saved: events.notices.send_notice checks and sends it."""
        notice = self.save(commit=False)
        notice.event = self.event
        notice.kind = self.cleaned_data["kind"]
        notice.audience = self.cleaned_data["audience"]
        notice.sent_by = sent_by
        if notice.kind != SessionNotice.MESSAGE:
            notice.subject = ""
        save_translation_fields(self, notice)
        if notice.kind != SessionNotice.MESSAGE:
            for language in notice.content_languages()[1:]:
                notice.set_translation(language, "subject", "")
        notice.changes = notices.changes_for(notice.kind, self.event, self.before())
        return notice


class CancelSessionForm(forms.ModelForm):
    """Cancelling a session (events.services.cancel, DATA_MODEL_NOTICES.md):
    whether to mail its families, and an optional note from the team in the
    dojo's languages, under the prepared `session_cancelled` mail."""

    notify = forms.BooleanField(
        label=_("Mail the families with a place or on the waiting list"), required=False, initial=True
    )

    class Meta:
        model = SessionNotice
        fields = ["message"]
        labels = {"message": _("A note from the team (optional)")}
        help_texts = {"message": _("For example why, or when the next session is. Plain text.")}
        widgets = {"message": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, event, **kwargs):
        kwargs.setdefault("instance", SessionNotice(event=event, kind=SessionNotice.CANCELLED))
        super().__init__(*args, **kwargs)
        self.fields["message"].max_length = settings.SESSION_NOTICE_MAX_LENGTH
        self.fields["message"].widget.attrs["maxlength"] = settings.SESSION_NOTICE_MAX_LENGTH
        groups = add_translation_fields(
            self, self.instance, lambda field: optional_copy(self.fields["message"], self.fields["message"].label)
        )
        # Only the note: a cancellation has no subject of its own.
        for _language, _name, names in groups:
            for name in [n for n in names if n.endswith("__subject")]:
                del self.fields[name]
                names.remove(name)
        self.translation_groups = bound_translation_groups(self, groups)

    def translations(self):
        """The note in the dojo's other languages, as SessionNotice.translations."""
        save_translation_fields(self, self.instance)
        return self.instance.translations


class BadgeForm(forms.ModelForm):
    """An award (events.Badge) on the organisation dashboard's Awards page
    (events.manage). Only the organisation defines awards; dojo teams only
    award them. The icon is one of the shipped award icons (linked from the
    image library, see core.image_library) or an uploaded raster image; an
    upload wins. SVG is deliberately not uploadable: it can carry script."""

    library_icon = forms.ChoiceField(required=False, label=_("Standard icon"))

    class Meta:
        model = Badge
        fields = [
            "name",
            "kind",
            "description",
            "criteria",
            "dojos",
            "threshold",
            "grants_belt",
            "library_icon",
            "icon",
        ]
        labels = {
            "name": _("Name"),
            "kind": _("Kind"),
            "description": _("Description"),
            "criteria": _("How to earn it"),
            "dojos": _("Dojos that can award it"),
            "threshold": _("Sessions needed"),
            "grants_belt": _("Also grants belt"),
            "icon": _("Icon"),
        }
        help_texts = {
            "kind": _(
                "A one-off is earned by doing something once; a milestone is reached by attending a number of sessions."
            ),
            "criteria": _("One-off only."),
            "dojos": _(
                "One-off only. Leave blank for any dojo's team to award it; pick specific dojos (e.g. the "
                "organisation dojo) to limit it to them. The organisation can always award it directly, from "
                "Assign awards."
            ),
            "threshold": _("Milestone only: how many sessions a ninja must attend."),
            "grants_belt": _("Milestone only, optional: reaching it also awards this belt."),
            "icon": with_upload_help(_("Optional: upload your own icon instead (square works best).")),
        }
        # The input classes come from core.forms.SiteBoundField.
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": _("e.g. Game Maker")}),
            "description": forms.TextInput(),
            "criteria": forms.TextInput(attrs={"placeholder": _("e.g. Build and share a playable game.")}),
            "threshold": forms.NumberInput(attrs={"min": 1}),
            "icon": forms.ClearableFileInput(attrs={"accept": "image/*"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        icons = sorted(path.name for path in LIBRARY_DIRS["awards"].iterdir() if path.is_file())
        self.fields["library_icon"].choices = [("", _("None, or my own upload"))] + [
            (name, Path(name).stem.replace("-", " ").capitalize()) for name in icons
        ]
        self.fields["library_icon"].initial = library_filename(self.instance.icon, "awards")
        self.fields["dojos"].queryset = Dojo.objects.order_by("name")
        self.fields["dojos"].label_from_instance = lambda dojo: (
            f"{dojo.name} ({_('organisation')})" if dojo.is_organisation else dojo.name
        )
        labels = {"name": _("Name"), "description": _("Description"), "criteria": _("How to earn it")}
        self.translation_groups = bound_translation_groups(
            self,
            add_translation_fields(
                self,
                self.instance,
                lambda field: optional_copy(self.fields[field], labels[field]),
            ),
        )

    def main_fields(self):
        """The award's own fields, without the per-language copies."""
        return [self[name] for name in self.Meta.fields]

    def clean(self):
        cleaned = super().clean()
        # A one-off never keeps a milestone's threshold or belt, so switching
        # the kind can't trip Badge.clean() over leftover values. Milestones
        # are never awarded by hand, so which dojos may award it is moot.
        if cleaned.get("kind") == Badge.ONE_OFF:
            cleaned["threshold"] = cleaned["grants_belt"] = None
        else:
            cleaned["dojos"] = Dojo.objects.none()
        return cleaned

    def save(self, commit=True):
        badge = super().save(commit=False)
        library_icon = self.cleaned_data.get("library_icon")
        if library_icon and not self.files.get("icon"):
            use_library_image(badge, "icon", "awards", library_icon)
        save_translation_fields(self, badge)
        if commit:
            badge.save()
            self.save_m2m()
        return badge


class AssignBadgeForm(forms.Form):
    """Award a one-off badge to a ninja directly, as the organisation
    (events.manage.badge_assign_ninja) — for organisation-run events whose
    registrations live on another system, with nothing local to check
    attendance against. The queryset is narrowed per ninja by the view (not
    yet earned); events.awards.award_badge_as_organisation decides for real."""

    badge = forms.ModelChoiceField(
        label=_("Badge"),
        queryset=Badge.objects.filter(kind=Badge.ONE_OFF).order_by("name"),
        empty_label=None,
        error_messages={"required": _("Pick a badge to award."), "invalid_choice": _("Pick a badge to award.")},
    )
    note = forms.CharField(label=_("Note (optional)"), required=False, max_length=300)


class _AnyOfMultipleChoiceField(forms.MultipleChoiceField):
    """Accepts any submitted value; SignUpForm keeps only its own children,
    so a stale or foreign id is left out instead of failing the whole form."""

    def valid_value(self, value):
        return True


class SignUpForm(forms.Form):
    """Which of `children` (Ninja.objects.signable_by) to sign up, in the
    order they were ticked. The page renders its own checkboxes (CLAUDE.md,
    "Forms": the event sign-up's children stay hand-written); this form only
    reads and checks them. `cleaned_data["selected"]` is the children, in
    order.

    With the session's yes/no `questions` (events.questions), each ticked
    child answers each one: `q-<child id>-<question id>` = yes|no.
    `cleaned_data["answers"]` is {child_id: {question_id: bool}}; a missing
    answer is in `question_errors` as (child id, question id)."""

    child = _AnyOfMultipleChoiceField(required=False)
    # The order the boxes were ticked in, tracked by bundle.js: a checkbox
    # list is always submitted in page order, whatever the click order.
    child_order = forms.CharField(required=False)

    def __init__(self, *args, children, questions=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.children = {str(child.id): child for child in children}
        self.questions = list(questions)
        self.question_errors = set()

    @staticmethod
    def answer_name(child_id, question_id):
        return f"q-{child_id}-{question_id}"

    def posted_answer(self, child_id, question_id):
        """ "yes", "no" or "" as posted, to fill the page in again."""
        value = self.data.get(self.answer_name(child_id, question_id)) if self.is_bound else None
        return value if value in ("yes", "no") else ""

    def ticked_ids(self):
        """The ids of this account's ticked children, in the order they were
        ticked. Read from the post itself, so a page shown again after an
        error can tick them again in that order (it decides who gets a place
        and who goes on the waiting list)."""
        submitted = self.data.getlist("child") if hasattr(self.data, "getlist") else self.data.get("child", [])
        ordered = [cid for cid in (self.data.get("child_order") or "").split(",") if cid]
        if set(ordered) != set(submitted):
            ordered = submitted  # no script, or a stale order: the page's order
        return [cid for cid in dict.fromkeys(ordered) if cid in self.children]

    def clean(self):
        data = super().clean()
        selected = [self.children[cid] for cid in self.ticked_ids()]
        if not selected:
            raise forms.ValidationError(_("Please select at least one child."))
        data["selected"] = selected
        answers = {}
        for child in selected:
            answers[child.id] = {}
            for question in self.questions:
                value = self.posted_answer(child.id, question.id)
                if value:
                    answers[child.id][question.id] = value == "yes"
                else:
                    self.question_errors.add((child.id, question.id))
        if self.question_errors:
            raise forms.ValidationError(_("Answer every question for each child you sign up."))
        data["answers"] = answers
        return data


class AnswersForm(forms.Form):
    """A family changes one child's answers to the session's yes/no
    questions (events.questions.change_answers), from the account page.
    The page renders its own radio buttons, like the sign-up page; this
    form reads `q-<question id>` = yes|no for every question.
    `cleaned_data["answers"]` is {question_id: bool}; a missing one is in
    `missing`."""

    def __init__(self, *args, questions, **kwargs):
        super().__init__(*args, **kwargs)
        self.questions = list(questions)
        self.missing = set()

    @staticmethod
    def answer_name(question_id):
        return f"q-{question_id}"

    def posted_answer(self, question_id):
        value = self.data.get(self.answer_name(question_id)) if self.is_bound else None
        return value if value in ("yes", "no") else ""

    def clean(self):
        data = super().clean()
        answers = {}
        for question in self.questions:
            value = self.posted_answer(question.id)
            if value:
                answers[question.id] = value == "yes"
            else:
                self.missing.add(question.id)
        if self.missing:
            raise forms.ValidationError(_("Answer every question."))
        data["answers"] = answers
        return data
