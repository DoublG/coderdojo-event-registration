"""Campaigns: one mailing to a segment's audience (DATA_MODEL.md §11,
phase 8). Every change of a campaign's state goes through here; the views
in mailing.manage only call these (CampaignError carries a message for the
person using the dashboard).

    draft ──launch──▶ queued ──(its time comes)──▶ sending ──(all out)──▶ completed
      ▲                 │                             │
      └─────────────────┴──────────cancel─────────────┘──▶ cancelled

- launch() checks the campaign, freezes the segment's definition in
  `segment_snapshot` and marks it queued. It doesn't queue mail itself.
- launch_due() (beat, every minute) starts every queued campaign whose
  `scheduled_at` has come (or that has none) with the launch_campaign task,
  resumes one whose queuing was interrupted, and completes those whose
  mail is all out.
- queue_chunk() (the launch_campaign task) resolves the frozen audience,
  only the accounts who want this kind of mail, and queues one mail each
  through mailing.services.send(), MAILING_CAMPAIGN_CHUNK_SIZE accounts at
  a time: the task then queues the next chunk behind whatever waits by then,
  so a campaign never holds up booking mail for long. `queued_up_to` is
  where it got; idempotency keys make it safe to run again after a crash.

While it's a draft, people can be added to a campaign's audience or taken
off it by hand (CampaignRecipient, add_recipient/remove_recipient, the
Recipients step); audience() always applies their mail preferences after
that, so adding someone never overrides their choice.

A dojo mailing (DATA_MODEL.md §25, `campaign.dojo` set) takes the same
path, with its own checks: always `dojo_news`, one of the prepared
audiences (campaigns.dojo_audiences) instead of a segment, the dojo's text in
the `dojo_message` template (in each recipient's language when the dojo
wrote it), replies to the dojo, never to a family that muted the dojo, and
at most MAILING_DOJO_MAILINGS_PER_30_DAYS launched per dojo.
"""

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.utils import timezone
from django.utils.translation import gettext as _

from campaigns import dojo_audiences
from campaigns.models import Campaign
from campaigns.models import CampaignRecipient as Recipient
from campaigns.segmentation.resolver import SegmentDefinition, SegmentResolver, serialize_segment
from core.content_languages import language_name_in_sentence
from mailing.categories import CAN_OPT_OUT, MailCategory
from mailing.models import ConsentEvent, DojoMailMute, EmailMessage, EmailTemplate
from mailing.preferences import subscribed_q
from mailing.rendering import FALLBACK_LANGUAGE
from mailing.services import send

if TYPE_CHECKING:
    from accounts.models import User
    from dojos.models import Dojo

Status = Campaign.Status
# One chunk takes seconds; a lock left by a worker that died mid-chunk only
# holds up the resume (launch_due) this long.
LAUNCH_LOCK_SECONDS = 5 * 60


# EmailMessage.status_reason of the mail a cancel withdrew.
CANCELLED = "The campaign was cancelled."


class CampaignError(Exception):
    pass


DOJO_TEMPLATE = dojo_audiences.FAMILY_TEMPLATE


def _dojo_of(campaign: Campaign) -> "Dojo":
    """A dojo mailing's dojo (only called once `campaign.is_dojo_mailing`)."""
    if campaign.dojo is None:
        raise ValueError("Not a dojo mailing.")
    return campaign.dojo


def wanting(accounts: "QuerySet[User]", dojo: "Dojo", category: str = MailCategory.DOJO_NEWS) -> "QuerySet[User]":
    """The accounts among `accounts` who want `category` mail from `dojo`:
    the category on and, for its news, the dojo not muted (a mute is about
    the families' news, never the team's own mail)."""
    accounts = accounts.filter(subscribed_q(category))
    if category == MailCategory.DOJO_NEWS:
        accounts = accounts.exclude(pk__in=DojoMailMute.objects.filter(dojo=dojo).values("user_id"))
    return accounts


def dojo_launches(dojo: "Dojo", now: datetime | None = None) -> int:
    """How many mailings to families `dojo` launched in the last 30 days (a
    cancelled one only counts when some of its mail went out; mail to its
    own team never counts)."""
    since = (now or timezone.now()) - timedelta(days=30)
    launched = Campaign.objects.filter(dojo=dojo, launched_at__gte=since, category=MailCategory.DOJO_NEWS)
    cancelled_unsent = launched.filter(status=Status.CANCELLED).exclude(
        emailmessage__status=EmailMessage.Status.SENT, emailmessage__is_test=False
    )
    return launched.exclude(pk__in=cancelled_unsent.values("pk")).count()


def _dojo_launch_problems(campaign: Campaign) -> list[str]:
    problems = []
    if campaign.status != Status.DRAFT:
        problems.append(_("Only a draft can be sent."))
    prepared = dojo_audiences.BY_KEY.get(campaign.audience)
    if prepared and (campaign.category, campaign.template_key) != (prepared.category, prepared.template):
        problems.append(_("A dojo's mail is news for its families, or mail for its team."))
    try:
        definition = dojo_audiences.definition(campaign.audience, _dojo_of(campaign), campaign.audience_params)
    except dojo_audiences.DojoAudienceError as error:
        problems.append(str(error))
    else:
        if not audience(campaign, definition).exists():
            problems.append(_("Nobody would get it: nobody in this audience wants this kind of mail from your dojo."))
    if not campaign.subject.strip() or not campaign.message.strip():
        problems.append(
            _("Write a subject and a message in %(language)s, your dojo's main language.")
            % {"language": language_name_in_sentence(campaign.main_language())}
        )
    if not _dojo_of(campaign).email:
        problems.append(_("Add your dojo's email address in its settings first: replies go there."))
    limit = settings.MAILING_DOJO_MAILINGS_PER_30_DAYS
    to_families = campaign.category == MailCategory.DOJO_NEWS
    if to_families and campaign.status == Status.DRAFT and dojo_launches(_dojo_of(campaign)) >= limit:
        problems.append(
            _("Your dojo already sent %(limit)s mails in the last 30 days, the most it can send.") % {"limit": limit}
        )
    if not EmailTemplate.objects.filter(key=campaign.template_key, language=FALLBACK_LANGUAGE).exists():
        problems.append(_("The mail layout for dojos is missing. Please tell the organisation."))
    return problems


def dojo_context(campaign: Campaign, user: "User") -> dict[str, str]:
    """The `dojo_message` / `dojo_team_message` variables for `user`: the dojo's text in their
    mail language when the dojo wrote it, else its main language."""
    from django.urls import reverse

    language = user.preferred_language or FALLBACK_LANGUAGE
    return {
        "dojo_name": _dojo_of(campaign).name,
        # An organisation dojo, or one that isn't public, has no page of its own.
        "dojo_url": settings.SITE_URL
        + (reverse("dojo_detail", kwargs={"dojo_id": campaign.dojo_id}) if _dojo_of(campaign).is_public else "/"),
        "subject": str(campaign.localized("subject", language)),
        "message": str(campaign.localized("message", language)),
    }


def _send_kwargs(campaign: Campaign) -> dict[str, Any]:
    if campaign.is_dojo_mailing:
        return {"dojo": _dojo_of(campaign), "reply_to": _dojo_of(campaign).email}
    return {}


def _mail(campaign: Campaign, user: "User") -> tuple[str, dict[str, Any]]:
    """(template_key, context) for `user`."""
    if campaign.is_dojo_mailing:
        return campaign.template_key, dojo_context(campaign, user)
    return campaign.template_key, campaign.context


def launch_problems(campaign: Campaign) -> list[str]:
    """What stops `campaign` from being launched, as readable sentences."""
    if campaign.is_dojo_mailing:
        return _dojo_launch_problems(campaign)
    problems = []
    if campaign.status != Status.DRAFT:
        problems.append("Only a draft can be launched.")
    if not CAN_OPT_OUT.get(campaign.category, False):
        problems.append("A campaign must be a kind of mail people can switch off (e.g. the newsletter).")
    if not EmailTemplate.objects.filter(key=campaign.template_key, language=FALLBACK_LANGUAGE).exists():
        problems.append(f"There's no English template “{campaign.template_key}” (the fallback for every language).")
    if campaign.segment is None and not _changes(campaign, Recipient.Kind.ADDED).exists():
        problems.append("Pick a segment: who should get it?")
    elif not audience(campaign).exists():
        problems.append("Nobody would get it: the segment matches nobody who wants this kind of mail.")
    return problems


def _resolved(campaign: Campaign, definition: "SegmentDefinition | None" = None) -> "QuerySet[User]":
    """Whom the campaign's audience picks, before anyone's preferences and
    before the hand-made changes: the frozen snapshot once launched, the
    live segment (or the dojo's prepared audience) while it's a draft."""
    resolver = SegmentResolver()
    if definition is None:
        definition = campaign.segment_snapshot
    if definition is None and campaign.is_dojo_mailing:
        try:
            definition = dojo_audiences.definition(campaign.audience, _dojo_of(campaign), campaign.audience_params)
        except dojo_audiences.DojoAudienceError:
            definition = None
    if definition is None and not campaign.is_dojo_mailing and campaign.segment is not None:
        return resolver.resolve(campaign.segment)
    return resolver.resolve_definition(definition)  # nobody without a definition


def _wanting(campaign: Campaign, accounts: "QuerySet[User]") -> "QuerySet[User]":
    """The accounts among `accounts` who want this campaign's kind of mail."""
    if campaign.is_dojo_mailing:
        return wanting(accounts, _dojo_of(campaign), campaign.category)
    return accounts.filter(subscribed_q(campaign.category))


def _changes(campaign: Campaign, kind: str) -> "QuerySet[Recipient]":
    """The hand-made changes of one kind (none for an unsaved stand-in, as
    campaigns.journeys uses)."""
    if campaign.pk is None:
        return Recipient.objects.none()
    return Recipient.objects.filter(campaign=campaign, kind=kind)


def candidates(campaign: Campaign, definition: "SegmentDefinition | None" = None) -> "QuerySet[User]":
    """Everyone the campaign is meant for, whether or not they want this kind
    of mail: the audience, plus the accounts added by hand (still only
    active adults with an address), minus those taken off by hand."""
    from accounts.models import User

    added = _eligible().filter(pk__in=_changes(campaign, Recipient.Kind.ADDED).values("user_id"))
    picked = _resolved(campaign, definition)
    return User.objects.filter(Q(pk__in=picked.values("pk")) | Q(pk__in=added.values("pk"))).exclude(
        pk__in=_changes(campaign, Recipient.Kind.REMOVED).values("user_id")
    )


def audience(campaign: Campaign, definition: "SegmentDefinition | None" = None) -> "QuerySet[User]":
    """Who the campaign reaches (or reached): its candidates, only the
    accounts who want this kind of mail (and, for a dojo's news, didn't mute
    the dojo). An account added by hand is no exception."""
    return _wanting(campaign, candidates(campaign, definition))


# --- the Recipients step: changing a draft's audience by hand ---------------------------


def _eligible() -> "QuerySet[User]":
    """Who a campaign can ever go to, as SegmentResolver: active adult
    accounts with an email address."""
    from accounts.models import User

    return User.objects.filter(is_active=True, account_type=User.ADULT).exclude(email="")


def addable(campaign: Campaign) -> "QuerySet[User]":
    """The accounts that can be added to `campaign` by hand. The
    organisation can add any account a campaign can go to; a dojo only its
    own families (mailing.dojo_families) and its managing team, never an
    account it has nothing to do with."""
    accounts = _eligible()
    if campaign.is_dojo_mailing:
        from mailing.dojo_families import active_since, family_accounts

        dojo = _dojo_of(campaign)
        accounts = accounts.filter(
            Q(pk__in=family_accounts(dojo, active_since()).values("pk"))
            | Q(pk__in=dojo.memberships.managers().values("user_id"))
        )
    return accounts


def _check_draft(campaign: Campaign) -> None:
    if not campaign.is_editable:
        raise CampaignError(_("Only a draft's recipients can be changed."))


def add_recipient(campaign: Campaign, user: "User", by: "User | None") -> None:
    """Put `user` on the draft's list: undoes a removal when the audience
    picks them anyway, otherwise adds them by hand."""
    _check_draft(campaign)
    if not addable(campaign).filter(pk=user.pk).exists():
        raise CampaignError(_("This account can't be added to this mail."))
    change = Recipient.objects.filter(campaign=campaign, user=user).first()
    if _resolved(campaign).filter(pk=user.pk).exists():
        if change is not None:
            change.delete()
        return
    if change is None:
        Recipient.objects.create(campaign=campaign, user=user, kind=Recipient.Kind.ADDED, changed_by=by)
    elif change.kind != Recipient.Kind.ADDED:
        change.kind, change.changed_by = Recipient.Kind.ADDED, by
        change.save(update_fields=["kind", "changed_by"])


def remove_recipient(campaign: Campaign, user: "User", by: "User | None") -> None:
    """Take `user` off the draft's list: undoes an addition, or keeps the
    audience from picking them."""
    _check_draft(campaign)
    change = Recipient.objects.filter(campaign=campaign, user=user).first()
    if change is not None and change.kind == Recipient.Kind.ADDED:
        change.delete()
        return
    if change is None and _resolved(campaign).filter(pk=user.pk).exists():
        Recipient.objects.create(campaign=campaign, user=user, kind=Recipient.Kind.REMOVED, changed_by=by)


def added_ids(campaign: Campaign) -> set[int]:
    return set(_changes(campaign, Recipient.Kind.ADDED).values_list("user_id", flat=True))


def removed(campaign: Campaign) -> "QuerySet[User]":
    """The accounts taken off by hand (to put them back)."""
    from accounts.models import User

    return User.objects.filter(pk__in=_changes(campaign, Recipient.Kind.REMOVED).values("user_id"))


def held_back(campaign: Campaign) -> "QuerySet[User]":
    """The accounts added by hand who won't get it: they don't want this
    kind of mail (or muted the dojo), or can no longer get mail at all."""
    from accounts.models import User

    added = User.objects.filter(pk__in=_changes(campaign, Recipient.Kind.ADDED).values("user_id"))
    return added.exclude(pk__in=audience(campaign).values("pk"))


def launch(campaign: Campaign, user: "User") -> None:
    if problems := launch_problems(campaign):
        raise CampaignError(_(" ").join(problems))
    if campaign.is_dojo_mailing:
        campaign.segment_snapshot = dojo_audiences.definition(
            campaign.audience, _dojo_of(campaign), campaign.audience_params
        )
    elif campaign.segment is not None:  # launch_problems() refuses a campaign without one
        campaign.segment_snapshot = serialize_segment(campaign.segment)
    campaign.status = Status.QUEUED
    campaign.launched_at = timezone.now()
    campaign.launched_by = user
    campaign.save(update_fields=["segment_snapshot", "status", "launched_at", "launched_by"])


def cancel(campaign: Campaign) -> None:
    """Stop a campaign that hasn't finished. Mail already queued but not yet
    sent is withdrawn; what's already out stays out."""
    if campaign.status not in (Status.DRAFT, Status.QUEUED, Status.SENDING):
        raise CampaignError(_("This campaign has already finished."))
    with transaction.atomic():
        campaign.status = Status.CANCELLED
        campaign.save(update_fields=["status"])
        _withdraw(campaign.pk)


def _withdraw(campaign_id: int) -> None:
    """A cancelled campaign's mail that hasn't gone out yet stays in."""
    EmailMessage.objects.filter(campaign_id=campaign_id, status=EmailMessage.Status.PENDING).update(
        status=EmailMessage.Status.SUPPRESSED,
        status_reason=CANCELLED,
    )


def send_test(campaign: Campaign, user: "User") -> EmailMessage:
    """The campaign's mail to its author, now, in their own language."""
    template_key, context = _mail(campaign, user)
    if not EmailTemplate.objects.filter(key=template_key).exists():
        raise CampaignError(_("There's no template “%(template_key)s”.") % {"template_key": template_key})
    if not user.email:
        raise CampaignError(_("Your account has no email address to send the test to."))
    return send(user, campaign.category, template_key, context, campaign=campaign, test=True, **_send_kwargs(campaign))


def queue_chunk(campaign_id: int, cursor: int) -> tuple[int, int | None]:
    """Queue the next chunk of the campaign's mail: up to
    MAILING_CAMPAIGN_CHUNK_SIZE accounts of the frozen audience after the
    account id `cursor`, in id order. The launch_campaign task runs one
    chunk and queues the next behind whatever is waiting by then, so mail
    sent meanwhile (a booking confirmation) never waits for a whole
    campaign (CAPACITY.md, finding 8).

    Returns (queued, next_cursor): next_cursor is None when there's nothing
    more to do, either because every mail is queued or because `cursor` is
    no longer where the campaign stands (another run moved on, so this one
    stops: at most one chain of chunks goes on)."""
    lock = f"mailing:campaign-launch:{campaign_id}"
    if not cache.add(lock, 1, LAUNCH_LOCK_SECONDS):
        return 0, None  # another run is busy with this campaign
    try:
        Campaign.objects.filter(pk=campaign_id, status=Status.QUEUED).update(status=Status.SENDING)
        campaign = Campaign.objects.get(pk=campaign_id)
        if campaign.status != Status.SENDING or campaign.queued_at or campaign.queued_up_to != cursor:
            return 0, None
        send_after = (
            campaign.scheduled_at if campaign.scheduled_at and campaign.scheduled_at > timezone.now() else None
        )
        accounts = list(
            audience(campaign).filter(pk__gt=cursor).order_by("pk")[: settings.MAILING_CAMPAIGN_CHUNK_SIZE]
        )
        keys = {user.pk: f"campaign:{campaign.pk}:{user.pk}" for user in accounts}
        done = set(
            EmailMessage.objects.filter(idempotency_key__in=keys.values()).values_list("idempotency_key", flat=True)
        )
        queued = 0
        for user in accounts:
            if keys[user.pk] in done:
                continue
            template_key, context = _mail(campaign, user)
            send(
                user,
                campaign.category,
                template_key,
                context,
                campaign=campaign,
                idempotency_key=keys[user.pk],
                send_after=send_after,
                **_send_kwargs(campaign),
            )
            queued += 1
        finished = len(accounts) < settings.MAILING_CAMPAIGN_CHUNK_SIZE
        next_cursor = accounts[-1].pk if accounts else cursor
        updated = Campaign.objects.filter(pk=campaign_id, status=Status.SENDING).update(
            queued_up_to=next_cursor, **({"queued_at": timezone.now()} if finished else {})
        )
        if not updated:
            # Cancelled while this chunk was being queued: withdraw what it added.
            _withdraw(campaign_id)
            return queued, None
        return queued, None if finished else next_cursor
    finally:
        cache.delete(lock)


def queue_mail(campaign_id: int) -> int:
    """Queue all the campaign's mail at once, chunk after chunk (for tests
    and commands; the site uses the launch_campaign task, which queues one
    chunk at a time). Returns how many new mails were queued."""
    campaign = Campaign.objects.get(pk=campaign_id)
    total = 0
    cursor: int | None = campaign.queued_up_to
    while cursor is not None:
        queued, cursor = queue_chunk(campaign_id, cursor)
        total += queued
    return total


def launch_due(now: datetime | None = None) -> list[tuple[int, int]]:
    """Beat, every minute: start what's due, resume what was interrupted,
    complete what's done. Returns the (id, cursor) pairs handed to
    launch_campaign."""
    from .tasks import launch_campaign

    now = now or timezone.now()
    fields = ("pk", "queued_up_to")
    due = (
        list(Campaign.objects.filter(status=Status.QUEUED, scheduled_at__isnull=True).values_list(*fields))
        + list(Campaign.objects.filter(status=Status.QUEUED, scheduled_at__lte=now).values_list(*fields))
        # Queuing that stopped halfway (a worker died between two chunks) goes
        # on from where it got. If the chain is still alive, one of the two
        # finds the cursor moved and stops.
        + list(Campaign.objects.filter(status=Status.SENDING, queued_at__isnull=True).values_list(*fields))
    )
    for campaign_id, cursor in due:
        launch_campaign.delay(campaign_id, cursor)

    open_statuses = [EmailMessage.Status.PENDING, EmailMessage.Status.SENDING]
    for campaign in Campaign.objects.filter(status=Status.SENDING, queued_at__isnull=False):
        if not campaign.emailmessage_set.filter(status__in=open_statuses, is_test=False).exists():
            Campaign.objects.filter(pk=campaign.pk, status=Status.SENDING).update(status=Status.COMPLETED)
    return due


def stats(campaign: Campaign) -> dict[str, int]:
    """The numbers for the campaign's page."""
    counts = dict(campaign.emailmessage_set.filter(is_test=False).values_list("status").annotate(n=Count("id")))
    result = {status: counts.get(status, 0) for status in EmailMessage.Status.values}
    result["queued"] = sum(counts.values())
    result["audience"] = audience(campaign).count()
    if campaign.launched_at:
        recipients = campaign.emailmessage_set.filter(is_test=False).values("user_id")
        result["unsubscribed"] = (
            ConsentEvent.objects.filter(
                user_id__in=recipients,
                category=campaign.category,
                subscribed=False,
                created_at__gte=campaign.launched_at,
            )
            # A dojo mailing: stopping every dojo's news, or this dojo's.
            .filter(Q(dojo__isnull=True) | Q(dojo=campaign.dojo_id))
            .values("user_id")
            .distinct()
            .count()
        )
    else:
        result["unsubscribed"] = 0
    result["rate_limit"] = settings.MAILING_BATCH_RATE_LIMIT
    return result
