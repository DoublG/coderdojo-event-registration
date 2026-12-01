# 32. Messages between a dojo and its families (not built — written up for review)

> Split out of [`DATA_MODEL.md`](DATA_MODEL.md) like §11, §25, §30 and §31. Written 1 December 2026
> for review before anything is built. Everything below is a proposal until the open points at the
> end are settled.

## What it's for

A dojo's team needs to reach the families of its children: to answer a question, follow up on a
booking or ask a parent something. A parent needs to reach the dojo and get an answer: "can my
daughter come without a laptop?", "we're running late", "my son was upset after Saturday". Today
everything goes by email, one way, and replies leave the site.

This feature adds **conversations on the site between a dojo and one family**. The dojo's whole team
sees them in a shared inbox; the family sees them on its account page. A new message is announced
by mail with a link back. Mail to many families at once stays where it is: the dojo's Mail page
(§25) and the session notices (§31).

## What's already there (and what it means for the design)

- **The dojo's own mail** (§25, `campaigns/dojo_views.py`): news from the champion to a prepared
  audience. It's `dojo_news`: families can switch it off or mute the dojo, at most
  `MAILING_DOJO_MAILINGS_PER_30_DAYS` = 4. It's one way, by design.
- **Session notices** (§31, `events/notices.py`): the session's team mails the families of one
  session about a change. That's `registration` mail and also one way.
- **Replies go to the dojo's email address** (`EmailMessage.reply_to` = `Dojo.email`, set by
  `campaigns.services.dojo_context` and `events.notices`). That address is optional. Without it, the
  mail has no `Reply-To`, so a family's reply goes to `DEFAULT_FROM_EMAIL`, a no-reply mailbox
  nobody reads (`mailing/tasks.py`). With it, the reply lands in one mailbox, often a volunteer's
  own, outside the site: no shared history, nothing for a new champion to pick up, and none of the
  site's privacy rules (retention, export, erasure) apply.
- **The contact form on a dojo's page** (PR #65, `dojos/contact.py`, not merged): a visitor's message
  becomes one mail per active champion and mentor, with the visitor as `Reply-To`. The team answers
  from their own mailbox, which hands the family a volunteer's private address and splits the
  conversation across several inboxes.
- **Notifications** (`notifications.services.notify`) show only in the management bells (dojo and
  organisation). Families have no inbox on the site, and the account page shows no notifications.
- **Who is "a family of the dojo"** already has one definition, `mailing/dojo_families.py`: a child's
  home dojo, or a visit in the last `MAILING_DOJO_NEWS_ACTIVE_DAYS`. The §25 audiences and the
  new-sessions digest use it.
- **Inbound mail**: the site already reads one mailbox, the bounce mailbox, over IMAP or POP3
  (`mailing/bounce.py`, `ProcessedImapMessage`). Replying by email (phase 3) can reuse that reader.

## Proposed decisions

1. **A conversation is between a dojo and one family account, never between two people.** Every
   active champion and mentor of the dojo sees every conversation of that dojo (a shared inbox).
   That gives continuity: a mentor who leaves takes nothing with them, and a new champion sees the
   history. It's also the safeguarding rule: there's no private channel between one adult volunteer
   and a family or a child. Each message shows who on the team wrote it (`User.team_name`) and the
   dojo, so the family knows who answered.
2. **Children never message, and never receive messages.** A ninja's own login sees no inbox and
   gets no message mail. Youth mentors (ninja accounts) don't see the dojo's inbox. Only adult
   accounts take part, as for every other mail a dojo sends.
3. **Who can write.**
   - *Team:* a new capability `MESSAGE_FAMILIES` in `dojos.access`, given to the champion and the
     mentors (they're the ones answering questions on the day). Restricting it to the champion is
     removing one entry, as with every capability.
   - *Family:* any active adult account can start a conversation with an **active, public** dojo
     (`Dojo.objects.public()`); no organisation dojo in phase 1. A parent asking a dojo before the
     first visit is exactly the case to support.
   - *Team-started conversations:* only to families of that dojo (the `dojo_families` definition,
     plus families with a place or a waiting-list spot at one of its sessions). The team can't use
     this to write to just anyone on the site.
4. **One family per conversation, no group messages.** Writing to many families stays on the Mail
   page (with consent, opt-out and the monthly limit) and in the session notices. To stop messages
   being used as unlimited bulk mail, a dojo can start at most `MESSAGES_TEAM_STARTED_PER_DAY`
   (proposal: 20) conversations a day. Replies are never limited.
5. **A conversation can be about something.** It can be linked to a child (`about_ninja`, one of the
   family's own children) and/or a session (`about_event`, one of the dojo's). The links prefill the
   subject and show as a card in the thread, so "about Saturday's session" is clear on both sides.
   Starting points:
   - family: *Message this dojo* on the dojo's page, on a child's card (per dojo), and on a booking
     (*Ask about this session*);
   - team: *Message the family* on the Members page, on an attendance row and on a session's
     registration list.
6. **The mail that announces a message.**
   - *To the family:* a new mail category, `MailCategory.MESSAGES` ("Messages from your dojo"),
     which **can't be switched off** (`CAN_OPT_OUT` False), like booking mail: it's a reply to the
     family or about their child, and a message they never see is worse than none. Bulk use is
     limited by decision 4. A hard bounce still blocks it. The mail holds the dojo's name, the
     subject, the message text and a link to the conversation. At most one mail per conversation
     per `MESSAGES_MAIL_DELAY_MINUTES` (proposal: 10). Messages sent in a quick back-and-forth go in
     one mail: a task (`conversations.tasks.announce`, default queue, `countdown`) queues it through
     `send()` after the delay, with every message still unread, and queues nothing when the family
     has read the conversation by then (`send()` itself can't withdraw a queued mail).
   - *To the team:* every new family message is a bell notification for each active champion and
     mentor (`dojos.team.notify_managers`). A new conversation also sends a `volunteer` mail to each
     of them (they can switch it off). A conversation still unanswered after 48 hours comes back
     under *Needs attention* on the dojo's dashboard.
7. **Replies to the one-way mails come back to the site.** The dojo's news (`dojo_message`) and the
   session notices get a line *Reply to <dojo>*, linking to a new conversation already about that
   mailing or session (phase 2). `Reply-To` then goes to the dojo's address only when the dojo has
   one, as today, and never to a no-reply mailbox.
8. **Text only.** No attachments or pictures in phases 1 and 2 (no upload handling, no image of a
   child sent around), at most 5,000 characters, and links shown as text. Under the box: "Don't
   write health details here: put allergies and medical notes on your child's page, where only the
   champion sees them." A message is shown exactly as written, never translated; the site around it
   follows the reader's language.
9. **Status and reading.** A conversation is `open` or `closed`. The team closes it when it's done,
   and a new message from either side opens it again. "Read" is kept per person
   (`ConversationRead`), so the team's inbox shows what each manager hasn't seen yet, and the family
   sees "Read by the dojo" once any manager opened it.
10. **Reporting to the organisation.** A family or a team member can report a conversation (*Report
    to CoderDojo Belgium*, with a reason). The organisation sees reported conversations, and only
    those, on a new page in the *Ninjas* area (`/manage/messages/reported/`). Opening one writes an
    access entry in the audit log (`core.audit.log_access`). The organisation doesn't read
    conversations otherwise; the Django admin can, for emergencies, through `LogAccessAdminMixin`.
11. **Privacy.**
    - *Classification:* `Conversation.family` and `Message.body` are `personal`; a team member's
      authorship is `export=False` for the family's export (someone else) and in the team member's
      own export.
    - *Export:* `subjects` = the family account, so the family's data export holds its conversations
      with every message (the team's replies too: they're about the family), showing the authors as
      their team names.
    - *Erasure:* erasing a family deletes its conversations. Erasing a team member anonymises the
      author (`keep_visible`: the frozen team name stays).
    - *Retention:* a new rule `messages` deletes a conversation `MESSAGES_RETENTION_DAYS` after its
      last message (proposal: 730, two years, like an inactive account). It goes in `DATA_MODEL.md`
      §16's table and in `docs/source/organisation/privacy.rst`.
    - *Audit log:* messages aren't recorded (like mail, the content would sit in the log a second
      time); only the organisation reading a reported conversation is.
12. **Where it lives.** A new domain app, `conversations` (not `messages`, which clashes with
    `django.contrib.messages`), in the domain layer of `[tool.importlinter]`. Every change goes
    through `conversations/services.py` (`start`, `reply`, `mark_read`, `close`, `reopen`, `report`;
    `ConversationError` with a user-facing message), the same pattern as `dojos.team` and
    `events.registrations`; views never create a `Message` themselves.

13. **Messages live in the account, as chat pages.** A family's conversations are part of its
    account area (`/account/messages/`, next to its children, bookings and mail preferences), not a
    separate site section, and they read like a chat app: one thread per conversation, newest message
    at the bottom, the family's own messages on the right and the dojo's on the left, the box to
    write in at the bottom. The dojo's inbox uses the same thread layout in its admin area. An open
    thread updates live over the Channels setup the bells already use, so an answer appears without
    reloading. Someone who is both a parent and on a dojo's team sees their own family's
    conversations in their account and the dojo's in the dojo's admin area, never mixed.

## Model

```mermaid
erDiagram
    DOJO ||--o{ CONVERSATION : "has"
    USER ||--o{ CONVERSATION : "family side"
    NINJA |o--o{ CONVERSATION : "about (optional)"
    EVENT |o--o{ CONVERSATION : "about (optional)"
    CONVERSATION ||--|{ MESSAGE : "holds"
    USER |o--o{ MESSAGE : "author (null after erasure)"
    CONVERSATION ||--o{ CONVERSATION_READ : "read by"
    USER ||--o{ CONVERSATION_READ : ""
    CONVERSATION {
        int dojo FK
        int family FK "an adult account"
        int about_ninja FK "nullable, one of the family's children"
        int about_event FK "nullable, one of the dojo's sessions"
        string subject "max 150"
        string status "open | closed"
        bool started_by_team
        datetime created_at
        datetime last_message_at "indexed: inbox order, retention"
        datetime reported_at "nullable"
        string report_reason
        int reported_by FK "nullable"
    }
    MESSAGE {
        int conversation FK
        int author FK "nullable, SET_NULL"
        bool from_team "which side, kept after the author is gone"
        string author_name "team name frozen at sending"
        text body "max 5000"
        datetime created_at
    }
    CONVERSATION_READ {
        int conversation FK
        int user FK
        datetime read_at "unique (conversation, user)"
    }
```

- `Conversation.clean()`/the service check: the family is an active adult; `about_ninja` is one of
  the family's children (`Ninja.objects.of_guardian`); `about_event` belongs to the dojo.
- Unread counts are one query per page (`last_message_at > read_at`, or no `ConversationRead` row).
  The nav's unread badge for families goes through `accounts/navigation.py` (cached per account), so
  `services.reply` clears that cache for the recipients.
- Small tables: a busy dojo might start a few conversations a week. `monitoring/capacity.py` gets
  rows per year for both (proposal: 20 conversations and 80 messages per dojo per year).

## Screens

### The chat page (shared by both sides)

One set of partials (`conversations/partials/_thread.html`, `_message.html`, `_compose.html`),
included by the family's page and the dojo's, so both look and behave the same.

- **Layout:** at the top a header with the other side's name (the dojo with its icon, or the family's
  name for the team), the subject and the "about" card (the child, the session with its date), and
  *Close*/*Reopen* and *Report* in a menu. In the middle the messages. At the bottom the box to write
  in, kept in view (`position: sticky`), with a *Send* button.
- **Messages as bubbles:** your own side on the right in the brand colour (`--primary` with
  `--on-primary` text), the other side on the left on `--surface-sunken`. On the team's side "your
  side" is the whole team: every team member's messages sit on the right, each with its author's
  name. Each message shows its time; a line marks each new day ("Today", "Yesterday", "Saturday
  14 November", in the reader's language). Several messages in a row from the same person are
  grouped under one name. Under the family's last message: "Read by the dojo" once a manager has
  opened it; under the team's last message, "Read" once the family has.
- **Opening a thread** shows the newest 50 messages, scrolled to the bottom (`CoderDojo.initChat` in
  `bundle.js`: viewport logic, which htmx can't do). *Show earlier messages* at the top loads the
  previous 50 over htmx (`hx-swap="afterbegin"`), keeping the scroll position.
- **Writing:** the box grows with its text up to a few lines; *Send* (or Ctrl/⌘+Enter) posts over
  htmx, the new bubble is added at the bottom and the box empties; Enter alone is a new line, as in
  the messages on a phone. A message that's refused (empty, too long, the conversation is reported)
  shows its error under the box and keeps the text. A closed conversation still has the box: writing
  opens it again.
- **Live:** `conversations.consumers.ConversationConsumer` at `/ws/conversations/<id>/`, the same
  pattern as the bells (`AllowedHostsOriginValidator(AuthMiddlewareStack(...))`, the check at
  `connect()`: the conversation's family, or an active manager of its dojo with `MESSAGE_FAMILIES`
  who meets the sign-in requirement; anyone else's socket is closed). `services.reply` sends the
  conversation's group an event, and the consumer pushes the new bubble rendered for that reader as
  an `hx-swap-oob="beforeend:#chat-log"` fragment, which `htmx-ext-ws` adds without client-side
  code; a message pushed to an open thread counts as read. The family's page shell loads
  `htmx-ext-ws` on these pages only. Without a connection (Redis down, the socket refused) the page
  still works: a reload shows the new messages.
- **Accessibility (WCAG 2.2 AA, `CODING_STANDARDS.md`):** the messages are a list in
  `role="log"` (`aria-live="polite"`, so a screen reader reads a new answer out), each message says
  who wrote it and when in text, not only by its side or colour ("You", "Anna, Dojo Ghent"); the
  heading order stays page → conversation; buttons are at least 24 px; at 320 px wide the bubbles
  take the full width with a margin on the other side, and the page doesn't scroll sideways. Without
  JavaScript, *Send* is a plain POST that redirects back to the thread's newest message
  (`#latest`), and *Show earlier messages* is a link with `?before=<id>`.
- Message text is shown as plain text (escaped, line breaks kept with `linebreaksbr`); links are
  shown but not made clickable (decision 8).

### Family: the account area

- **Messages** in the account menu and on the account page (`account_home`), with a badge of unread
  conversations (through `accounts/navigation.py`, cleared by `services.reply` for the family).
  The account page shows a *Messages* card at the top while something is unread: the newest three
  conversations with the dojo, the start of the last message and its time.
- **`/account/messages/`**: the list of conversations, like a chat app's list. Each row has the
  dojo's icon and name, the subject, the start of the last message, its time, and an unread dot;
  unread first, then newest. On a wide screen the list and the open conversation sit side by side
  (two panes; the list is a `<nav>` with its own heading); on a phone the list is its own page and
  the conversation opens full screen with a back link.
- **`/account/messages/<id>/`**: the chat page. Like every family page it's scoped to
  `request.user` and 404s for any conversation that isn't the account's (the same as
  `accounts.views._get_own_ninja`).
- **`/account/messages/new/?dojo=<id>[&ninja=<id>][&event=<id>]`**: a new conversation, shown as an
  empty chat page with the subject field above the box; the first *Send* creates it. Reached from
  *Message this dojo* on the dojo's page, on a child's card (one link per dojo the child goes to) and
  on each booking (*Ask about this session*). Logged out, the dojo's page offers the contact form
  instead (open point 2).
- A ninja's own login has no *Messages* link, and these URLs 404 for it (decision 2).

### Dojo admin area

- *Messages* in the sidebar with an unread count, the same two-pane list and chat page inside
  `dojos/_admin_base.html` (`/dojos/<id>/messages/`, `/dojos/<id>/messages/<conversation_id>/`).
  The list filters open/closed/all and searches by family name or subject; each row also shows the
  child's name when the conversation is about one.
- *Message the family* on the Members page, the attendance rows and the session's registrations
  opens a new conversation the same way (`/dojos/<id>/messages/new/?family=<id>&ninja=<id>`).
- Families' addresses are never shown, as with the dojo's mail.

### Organisation

- *Reported messages* (*Ninjas* area): the list of reported conversations and the same chat page,
  read-only (no box), with the report's reason and who reported it.

## Phases

1. **Conversations started by a family.** The app, model, service and privacy declarations;
   `MESSAGE_FAMILIES`; *Message this dojo* (dojo page, child card, booking); the chat pages: the
   family's *Messages* in its account area (with the account page's card and the menu badge) and the
   dojo's inbox in its admin area, both live over Channels (`ConversationConsumer`, tested with
   `TransactionTestCase` like the bells' consumers) and checked with `check_a11y.py`; the `MESSAGES`
   category and its two mail templates (to the family, to the team) in en/nl/fr; the bell; the
   dashboard's *Needs attention* row; retention, export and erasure; tests (gating, the 404 for
   someone else's conversation, a ninja login gets nothing, the limits, the mail delay, the
   consumer's access check); help-centre pages for families and teams in three languages.
2. **The team starts conversations and replies come back to the site.** *Message the family* from
   Members, attendance and registrations, with the daily limit; the *Reply to <dojo>* line in the
   dojo's news and the session notices; reporting and the organisation's page.
3. **Replying by email.** Each message mail gets its own reply address (`messages+<token>@…`, a
   signed token per conversation and recipient) on an inbound mailbox read like the bounce mailbox
   (`mailing/bounce.py`'s `ImapMailbox`/`Pop3Mailbox`). The reply's new text is cut from the quoted
   mail and posted as a message by that account, through `services.reply`. Mail from an address that
   doesn't match the token's account is dropped. Production needs that mailbox at Level27.

## Open points

1. **Co-guardians.** Does a conversation with one parent show to the child's other guardians? The
   proposal says no: it belongs to the account that wrote it or was written to. Separated parents
   (§27) are the reason to be careful. A team-started conversation about a child could instead go to
   every responsible guardian of that child (`RESPONSIBLE_RELATIONS`). Pick one.
2. **The contact form (PR #65).** Proposal: merge it for visitors who aren't logged in, and send
   logged-in visitors to a conversation instead. Once phase 3 exists, a visitor's message could start
   a conversation tied to their address, answered by a reply link without an account. Or drop the
   anonymous form and ask visitors to make an account first, which is simpler but shuts out someone
   just asking.
3. **The message text in the announcing mail.** With it, families read and answer without logging in
   (better for most people); without it, the mail holds no personal content and the site is the only
   place to read it. The proposal includes it; the mail's content is cleared after
   `MAIL_CONTENT_RETENTION_DAYS` (365) either way.
4. **The two numbers:** 20 team-started conversations a day, and two years of retention after the
   last message.
5. **Organisation dojos** (CoderDojo Girlz, Coolest Projects): leave them out of phase 1, or let
   families message their team too?
6. **Mentors or only the champion?** The proposal gives `MESSAGE_FAMILIES` to both.
