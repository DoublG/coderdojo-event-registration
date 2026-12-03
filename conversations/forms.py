from django import forms
from django.utils.translation import gettext_lazy as _

from core.uploads import DOCUMENT_UPLOAD_HELP, validate_document_upload

from .models import ChatSettings
from .services import MAX_LENGTH


class ComposeForm(forms.Form):
    """The box at the bottom of a chat. `about_ninja`/`about_event` offer the
    family's children and the dojo's coming sessions (queries.about_choices);
    the service checks them again."""

    body = forms.CharField(
        label=_("Message"),
        required=False,
        max_length=MAX_LENGTH,
        widget=forms.Textarea(attrs={"rows": 1, "placeholder": _("Write a message"), "autocomplete": "off"}),
    )
    reply_to = forms.IntegerField(required=False, widget=forms.HiddenInput)
    thread_root = forms.IntegerField(required=False, widget=forms.HiddenInput)
    answers = forms.IntegerField(required=False, widget=forms.HiddenInput)
    also_to_channel = forms.BooleanField(label=_("Also send to the chat"), required=False)
    attachment = forms.FileField(
        label=_("File"),
        required=False,
        validators=[validate_document_upload],
        help_text=DOCUMENT_UPLOAD_HELP,
    )
    send_at = forms.DateTimeField(
        label=_("Send later"),
        required=False,
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        help_text=_("Leave empty to send now."),
    )
    about_ninja = forms.TypedChoiceField(label=_("About a child"), required=False, coerce=int, empty_value=None)
    about_event = forms.TypedChoiceField(label=_("About a session"), required=False, coerce=int, empty_value=None)

    def __init__(self, *args, children=(), sessions=(), team_chat=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not team_chat:
            del self.fields["send_at"]
            del self.fields["attachment"]
        self.fields["about_ninja"].choices = [("", _("No child"))] + [(c.pk, c.name) for c in children]
        self.fields["about_event"].choices = [("", _("No session"))] + [
            (e.pk, f"{e.name} · {e.start_time:%d/%m}") for e in sessions
        ]
        if not children:
            del self.fields["about_ninja"]
        if not sessions:
            del self.fields["about_event"]

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("body") or "").strip() and not cleaned.get("attachment"):
            self.add_error("body", _("Write a message first."))
        return cleaned


class EditMessageForm(forms.Form):
    body = forms.CharField(label=_("Message"), max_length=MAX_LENGTH, widget=forms.Textarea(attrs={"rows": 3}))


class VisitorMessageForm(forms.Form):
    """Someone without an account writes to a dojo from its page
    (`views.chat_visitor_write`, `conversations.visitors`). `website` is a
    honeypot: hidden from people, filled in by robots."""

    name = forms.CharField(label=_("Your name"), max_length=100)
    email = forms.EmailField(
        label=_("Your email address"),
        max_length=254,
        help_text=_("You confirm your message from this mailbox, and the team's answers arrive here."),
    )
    message = forms.CharField(
        label=_("Your message"),
        max_length=MAX_LENGTH,
        widget=forms.Textarea(attrs={"rows": 7}),
        help_text=_("Please don't write health information about a child here."),
    )
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"autocomplete": "off", "tabindex": "-1"}))


class ReportChatForm(forms.Form):
    reason = forms.CharField(
        label=_("What's wrong?"),
        max_length=MAX_LENGTH,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_(
            "CoderDojo Belgium reads this chat only because you report it. Say briefly what worries you; "
            "you don't need to copy the messages."
        ),
    )


class ChatSettingsForm(forms.Form):
    mail_frequency = forms.ChoiceField(
        label=_("Mail me about new messages"),
        choices=ChatSettings.FREQUENCY_CHOICES,
        widget=forms.RadioSelect,
        help_text=_(
            "Once a day is one mail at 18:00 with everything you haven't read. To get no mail about messages "
            'at all, switch off "Messages from your dojo" in your mail preferences. The dojo\'s team then sees '
            '"Not notified" under its messages to you.'
        ),
    )


class _TeamMembersField(forms.ModelMultipleChoiceField):
    widget = forms.CheckboxSelectMultiple

    def label_from_instance(self, obj):
        return obj.team_name


class NewChannelForm(forms.Form):
    """A team channel with the members its maker picks (`services.create_channel`)."""

    title = forms.CharField(label=_("Name"), max_length=80, help_text=_('For example "saturday-crew" or "laptops".'))
    description = forms.CharField(
        label=_("What it's for"), required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2})
    )
    members = _TeamMembersField(label=_("Members"), queryset=None, required=False)

    def __init__(self, *args, team, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["members"].queryset = team


class DirectMessageForm(forms.Form):
    """A direct message to one to seven team members (`services.start_direct`)."""

    members = _TeamMembersField(label=_("Write to"), queryset=None)

    def __init__(self, *args, team, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["members"].queryset = team


class ChannelSettingsForm(forms.Form):
    title = forms.CharField(label=_("Name"), max_length=80)
    description = forms.CharField(
        label=_("What it's for"), required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2})
    )


class AddMembersForm(forms.Form):
    members = _TeamMembersField(label=_("Add to the channel"), queryset=None)

    def __init__(self, *args, candidates, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["members"].queryset = candidates


class PollForm(forms.Form):
    """A poll in a team chat (`services.create_poll`)."""

    CLOSES_CHOICES = [("", _("Stays open")), ("1", _("In a day")), ("3", _("In three days")), ("7", _("In a week"))]

    question = forms.CharField(label=_("Question"), max_length=300)
    options = forms.CharField(
        label=_("Answers"),
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("One answer per line, 2 to 10."),
    )
    multiple = forms.BooleanField(label=_("People can pick more than one answer"), required=False)
    anonymous = forms.BooleanField(label=_("Anonymous: only the counts show, not who answered what"), required=False)
    closes = forms.ChoiceField(label=_("Closes"), choices=CLOSES_CHOICES, required=False)

    def option_lines(self) -> list[str]:
        return [line for line in self.cleaned_data["options"].splitlines() if line.strip()]


class AvailabilityPollForm(forms.Form):
    """Who's available for a session (`services.create_availability_poll`)."""

    event = forms.ModelChoiceField(label=_("Session"), queryset=None, empty_label=None)

    def __init__(self, *args, sessions, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["event"].queryset = sessions
        self.fields["event"].label_from_instance = lambda event: f"{event.name} · {event.start_time:%d/%m %H:%M}"


class _ChildrenField(forms.ModelMultipleChoiceField):
    widget = forms.CheckboxSelectMultiple

    def label_from_instance(self, obj):
        return obj.full_name


class NewGroupForm(forms.Form):
    """An announcement group of the families of the children the team picks
    (`services.create_group`)."""

    title = forms.CharField(
        label=_("Name"), max_length=80, help_text=_('For example "Scratch group" or "Robot club".')
    )
    children = _ChildrenField(
        label=_("Children whose families are in it"),
        queryset=None,
        help_text=_("Each child's parents and legal guardians get it. Families never see who else is in the group."),
    )

    def __init__(self, *args, children, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["children"].queryset = children


class AddChildrenForm(forms.Form):
    children = _ChildrenField(label=_("Add the families of"), queryset=None)

    def __init__(self, *args, children, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["children"].queryset = children


class ChatSearchForm(forms.Form):
    q = forms.CharField(label=_("Search for"), required=False, max_length=200)
    author = forms.CharField(label=_("Written by"), required=False, max_length=150)
    files = forms.BooleanField(label=_("Only messages with a file"), required=False)
    chat = forms.IntegerField(required=False, widget=forms.HiddenInput)
