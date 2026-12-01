from django import forms
from django.utils.translation import gettext_lazy as _

from .models import ChatSettings
from .services import MAX_LENGTH


class ComposeForm(forms.Form):
    """The box at the bottom of a chat. `about_ninja`/`about_event` offer the
    family's children and the dojo's coming sessions (queries.about_choices);
    the service checks them again."""

    body = forms.CharField(
        label=_("Message"),
        max_length=MAX_LENGTH,
        widget=forms.Textarea(attrs={"rows": 1, "placeholder": _("Write a message"), "autocomplete": "off"}),
    )
    reply_to = forms.IntegerField(required=False, widget=forms.HiddenInput)
    about_ninja = forms.TypedChoiceField(label=_("About a child"), required=False, coerce=int, empty_value=None)
    about_event = forms.TypedChoiceField(label=_("About a session"), required=False, coerce=int, empty_value=None)

    def __init__(self, *args, children=(), sessions=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["about_ninja"].choices = [("", _("No child"))] + [(c.pk, c.name) for c in children]
        self.fields["about_event"].choices = [("", _("No session"))] + [
            (e.pk, f"{e.name} · {e.start_time:%d/%m}") for e in sessions
        ]
        if not children:
            del self.fields["about_ninja"]
        if not sessions:
            del self.fields["about_event"]


class EditMessageForm(forms.Form):
    body = forms.CharField(label=_("Message"), max_length=MAX_LENGTH, widget=forms.Textarea(attrs={"rows": 3}))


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
