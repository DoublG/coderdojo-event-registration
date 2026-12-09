from lib import BASE, Journey, django, mail_ids, mail_shot, sync_playwright  # noqa: F401

PAGES = [
    (
        "/manage/",
        "overview",
        "Overview",
        "Logging in (with two-step login) lands on the organisation's overview: what needs attention, each with a button to the page that deals with it, CoderDojo Belgium in figures (member dojos, sessions, people; counts only), a map with the active dojos per province and a dot per dojo and quick links to the pages the role opens. The sidebar groups its pages by area (Dojos, Communication, Public site, Ninjas, Accounts, Organisation), and its switcher also lists the organisation's own events (Coolest Projects, CoderDojo Girlz).",
    ),
    (
        "/manage/dojos/",
        "dojos",
        "All dojos",
        "Every dojo: its status, province, champion, team size and next session, searchable by a dojo or a team member, and filtered by status or by what needs attention.",
    ),
    (
        "/manage/dojos/51/",
        "dojo",
        "One dojo",
        "Who's on the team, with their contact details and background checks, and temporary access to the dojo's admin area: 12 hours, with a reason and the password, only with a valid background check. The champion and the other admins are told.",
    ),
    (
        "/manage/campaigns/",
        "campaigns",
        "Campaigns",
        "One-off mailings to a segment, with their results (queued, sent, bounced, suppressed).",
    ),
    (
        "/manage/campaigns/2/",
        "campaign",
        "A campaign",
        "Edit a draft, preview it in every language, see the audience count and a sample, send yourself a test, then launch (now or scheduled). The audience is frozen at launch.",
    ),
    ("/manage/segments/", "segments", "Segments", "Audiences described without code, with live counts."),
    (
        "/manage/segments/2/",
        "segment",
        "The segment builder",
        "Groups of rules about accounts or about 'the same child' (age, gender, belt, home dojo, engagement stage, distance to a dojo, ...), ANDed or ORed and nested. Child rules only reach guardians who consented.",
    ),
    (
        "/manage/journeys/",
        "journeys",
        "Journeys",
        "Standing campaigns that run daily, e.g. a 'we miss you' mail the week a child becomes at risk of dropping out.",
    ),
    (
        "/manage/templates/",
        "templates",
        "Mail templates",
        "Every mail the site sends, in English, Dutch and French, and what uses it.",
    ),
    (
        "/manage/mail/",
        "queue",
        "Mail queue",
        "Waiting and failed mail, bounces and blocked addresses, with a warning when the workers seem down. Failed mail is sent again with one click (one by one or all at once), an address is blocked by hand when someone asks us to stop, and unblocked once it works again.",
    ),
    (
        "/manage/mail/log/",
        "mail-log",
        "Mail log",
        "Every mail the site sent, newest first, searchable by address or subject and filtered by status or kind: to answer 'did they get our mail?'. A subject opens that mail.",
    ),
    (
        None,  # the newest session reminder sent, looked up below
        "mail",
        "One mail",
        "What happened to one mail (template, language, attempts, the mail server's answer, bounces) and its text as it was sent. Links that work on their own, like the unsubscribe link here, show as [link hidden]; the full text is only in the Django admin.",
    ),
    (
        "/manage/promotions/",
        "promotions",
        "Promotions",
        "Feature events (e.g. Coolest Projects) on the homepage and elsewhere, for a set period.",
    ),
    ("/manage/sponsors/", "sponsors", "Sponsors", "The homepage's 'Made possible by'."),
    (
        "/manage/awards/",
        "awards",
        "Awards",
        "Only the organisation defines badges: one-off badges dojos can award, and milestone badges earned by attendance (which can grant a belt).",
    ),
    (
        "/manage/privacy/",
        "privacy",
        "Privacy requests",
        "Find any account to export its data, change its email address or delete it, and see the accounts retention is holding back.",
    ),
    (
        "/manage/people/",
        "people",
        "People",
        "Who holds which organisation role (admin, board, reviewer), invitations for people without an account, and open Django admin access.",
    ),
    (
        "/manage/security/",
        "security",
        "Sign-in policy",
        "Which roles must use two-step login or passkeys, from which date; and turning off someone's two-step login when they've lost their phone.",
    ),
    (
        "/manage/audit-log/",
        "audit",
        "Audit log",
        "Who changed what, and who viewed sensitive data. Read-only; health and security fields are hidden.",
    ),
    (
        "/manage/django-admin/",
        "django-admin",
        "Django admin on request",
        "The Django admin is for technical fixes only: an organisation role asks for it with a reason and their password, for 12 hours, and the other admins are notified.",
    ),
]
with sync_playwright() as pw:
    j = Journey("organisation", pw)
    j.login("org-priya-nair")
    reminder = (
        django(
            "from mailing.models import EmailMessage as M; "
            "print(M.objects.filter(status='sent', template_key='session_reminder').exclude(body='').latest('pk').pk)"
        )
        .strip()
        .splitlines()[-1]
    )
    for path, key, title, text in PAGES:
        j.go(path or f"/manage/mail/{reminder}/")
        j.shot(key, title, text, max_h=2000)
    j.save({"persona": "Organisation admin", "who": "org-priya-nair (organisation admin role, two-step login)"})
