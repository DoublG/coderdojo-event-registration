# 32. Chat: a dojo with its families and its team (not built — written up for review)

> Split out of [`DATA_MODEL.md`](DATA_MODEL.md) like §11, §25, §30 and §31. Written 1 December 2026
> for review before anything is built; revised the same day (one chat per dojo and family, the mails
> in the same timeline, replying by email for every dojo mail, mail notifications that can be
> switched off) and again after review: a mail is only a tile saying what went out and whether it
> arrived, and the team sees whether each of its messages was mailed; and once more: chat is how a
> dojo talks to specific families and to its own team, with group chats). Everything below is a proposal until the open points at the end are settled.

## What it's for

A dojo's team needs to reach the families of its children: to answer a question, follow up on a
booking or ask a parent something. A parent needs to reach the dojo and get an answer: "can my
daughter come without a laptop?", "we're running late", "my son was upset after Saturday". Today
everything goes by email, one way, and replies leave the site.

This feature makes **chat the way a dojo talks to specific people**: to one family, to a group of
families (the families of a session, the parents of a Scratch group), and within its own team (the
whole team, a session's team, a few mentors, two mentors between themselves). Families find their
chats in their account, the team in the dojo's admin area, all chat-style and live.

A family's own chat with a dojo also shows **a tile for every mail the family got about that dojo**
(bookings, reminders, the dojo's news, session changes), and under each team message whether the
family was told about it by mail, so both sides can see what went out and whether it arrived. A
family can **answer any of those mails by email** and the answer lands in its chat. New messages are
announced by mail, and each person chooses how often (or not at all). Mail to a large audience with
consent rules (the dojo's news, §25) and the official session notices (§31) stay as they are and show
up as tiles afterwards.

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
- **Every mail is already a row** (`mailing.EmailMessage`: account, category, template, subject,
  body, status, `sent_at`, `bounced_at`, and a `dojo`). That's the history the chat can show. But
  only the dojo's news and the session notices set `dojo` today: the booking, waiting-list and
  reminder mails go through `mailing.automated._queue`'s callers without it. The field only mutes
  `dojo_news`, so setting it on the others changes nothing about who gets them.
- **A mail's content doesn't stay forever:** the retention job clears its subject and body after
  `MAIL_CONTENT_RETENTION_DAYS` (365); the row stays, with its date, kind and status.
- **Mail bodies hold the family's own links.** Every mail in a category people can switch off
  carries a signed unsubscribe link that never expires (`mailing.services.unsubscribe_url`). So the
  dojo's team must never see the body of a mail a family got: anyone on the team could use the link.
- **Notifications** (`notifications.services.notify`) show only in the management bells (dojo and
  organisation). Families have no inbox on the site, and the account page shows no notifications.
- **Who is "a family of the dojo"** already has one definition, `mailing/dojo_families.py`: a child's
  home dojo, or a visit in the last `MAILING_DOJO_NEWS_ACTIVE_DAYS`. The §25 audiences and the
  new-sessions digest use it.
- **Inbound mail**: the site already reads one mailbox, the bounce mailbox, over IMAP or POP3
  (`mailing/bounce.py`: `ImapMailbox`, `Pop3Mailbox`, `ProcessedImapMessage`, so nothing is handled
  twice). Replies by email reuse that reader on a second mailbox. No library for cutting the quoted
  text out of a reply is installed yet.

## Proposed decisions

### Who talks to whom

1. **The kinds of chat.** Every chat belongs to one dojo. There are five kinds:

   | Kind | Who's in it | Who can read it | Do families see each other? |
   |---|---|---|---|
   | **Family chat** | one family account and the dojo's team | every active champion and mentor of the dojo, and that family | no |
   | **Announcement group** | families the team picked, or the families of a session (kept in step with its bookings), and the team | every active champion and mentor; each family sees the team's messages only | **no**: a family's answer goes to its own family chat |
   | **Open family group** | families who accepted an invitation, and the team | every active champion and mentor, and the families who joined | yes, by first name only, after each one accepted |
   | **Team group** | the whole team (always there, kept in step with the memberships), a session's team (kept in step with `Event.team`), or team members someone picked | its members | no families |
   | **Direct team chat** | two team members | the two of them | no families |

   - *The shared inbox for families.* Every chat that has a family in it (the first three kinds) is
     read by the whole team, never by one volunteer alone: a mentor who leaves takes nothing with
     them, a new champion sees the history, and there's never a private channel between one adult
     volunteer and a family or a child. Each team message shows who wrote it (`User.team_name`).
   - *Team chats are private to their members.* Team groups and direct chats are between adults on
     the team (decision 2), so they work like any team's chat app: only the members read them.
   - *No family-to-family chat.* Families never get a list of other families and can't write to one
     another directly; the only place they meet is an open group they chose to join.
2. **Children never message, and never receive messages.** A ninja's own login sees no chat and gets
   no message mail; the mails it gets itself (its own bookings) stay out of any chat. Youth mentors
   (ninja accounts) are in no chat in phases 1 to 4, also not their session's team group, even though
   they're on its team (open point 9). Only adult accounts take part.
3. **Who can write, and who can start what.**
   - *Team:* a new capability `MESSAGE_FAMILIES` in `dojos.access` (champion and mentors) for every
     chat with families: answering, starting a family chat, making and running groups. Team groups
     and direct team chats need only an active champion or mentor membership. Restricting families
     to the champion is removing one entry, as with every capability.
   - *Family:* any active adult account can write to an **active, public** dojo
     (`Dojo.objects.public()`) in its family chat; no organisation dojo in phase 1. A parent asking a
     dojo before the first visit is exactly the case to support. A family never starts a group.
   - *Which families the team can reach:* only families of that dojo (the `dojo_families`
     definition, plus families with a place or a waiting-list spot at one of its sessions), in a
     family chat or a group. The team can't use chat to write to just anyone on the site.
   - *Picking families by their children:* the team usually thinks in children ("Emma's parents",
     "the Saturday Scratch group"), so pickers list children and reach their families: every
     responsible guardian (`RESPONSIBLE_RELATIONS`) of each child picked, each in their own account
     (open point 1).
4. **Groups, and the line with the dojo's news.** A group is for the people of something concrete:
   a session, a club within the dojo, a few families who asked to be kept up to date. The dojo's news
   to everyone, with its consent rules and monthly limit, stays on the Mail page (§25), and the
   official change notices stay in §31.
   - *Size:* at most `MESSAGES_GROUP_MAX` (proposal: 60) families in a group; a session's group
     follows its bookings and may have more.
   - *Announcement groups* reach families without asking them first, so the team can add at most
     `MESSAGES_TEAM_FIRST_PER_DAY` (proposal: 20) families a day to groups and family chats that
     haven't heard from the team in the last 30 days. A session's group is exempt: those families
     booked that session.
   - *Open family groups* show families to each other, which reveals that their child goes to that
     dojo. So a family is only invited (a message in its family chat with *Join* / *No thanks*) and
     joins when it says yes; until then it isn't in the group at all. A joined family sees the
     group's history and the other members' first names, never their surnames, addresses or
     children.
   - *Leaving:* a family can leave any group (a session's group too) and mute any chat; a team
     member can leave a group they were picked into, not the whole-team group or their session's.
   - *Groups that end:* a session's groups (families and team) close 30 days after the session:
     read-only, then gone with their messages (decision 13).
5. **A message can be about something.** Each message can point at a child and/or one of the dojo's
   sessions (`about_ninja`, `about_event`), shown as a small card above the bubble, so "about
   Saturday's session" is clear. In a family chat the child is one of that family's; in a group it
   can only be a session, never a child (no child is named to other families). Starting points:
   - family: *Message this dojo* on the dojo's page, on a child's card (per dojo), and on a booking
     (*Ask about this session*), each opening its family chat with the card filled in;
   - team: *Message the family* on the Members page, on an attendance row and on a session's
     registration list; *Message the session's families* and *Message the session's team* on a
     session's page; *New group* in the inbox.

### The chat is the whole history

6. **Mails show up in the family chat as tiles.** Only a family chat (never a group) has them. Its timeline merges the messages with the mails the family
   account got about that dojo, by time: the dojo's news (§25), session notices (§31), booking
   confirmations, waiting-list mails, promotions from the waiting list, and reminders. They appear as
   tiles between the bubbles (decision 7), so the family sees "Reminder: Saturday's session" and then its own question about it.
   - *Never in a chat:* account and security mail (`service`: login links, password resets, email
     changes), volunteer mail, the organisation's newsletter and campaigns. The mail that announces a chat message gets no tile of its own: its delivery shows
     under the message it announced (decision 9).
   - *Which rows:* the account's `EmailMessage` rows with `dojo` = this dojo, in those categories,
     that were actually sent (`sent`, `bounced`, `failed`); never `suppressed` rows (they'd show the
     family's preferences) or test mails.
   - *Every mail about a dojo records it:* `mailing/automated.py` passes the session's dojo for the
     booking, waiting-list and reminder mails, as the dojo's news and the notices already do. Mail
     sent before that change has no dojo and isn't shown (no backfill: the body is the only place
     the dojo is named).
7. **A tile says what went out, not what it said.** The point is a record: which mailings and
   notices reached the family, when, and whether they arrived. A tile shows an envelope icon, the
   kind of mail ("Booking confirmed", "Reminder", "News from Dojo Ghent", "Session changed"), the
   subject, when it was sent, and "Couldn't be delivered" for a bounced or failed mail. Both sides
   see the same tile, and **neither can open the mail's text** from the chat: the family has it in
   its mailbox, and the body holds the family's own links (the unsubscribe link never expires), which
   the team must never see. After a year the subject is cleared with the rest of the mail's content
   (`MAIL_CONTENT_RETENTION_DAYS`); the tile then shows only the kind and the date.
8. **Answering by email lands in the chat.** Every mail that shows up in a chat (decision 6) and
   every mail announcing a message (decision 9) gets a reply address of its own,
   `reply+<token>@<replies domain>`, as `Reply-To`, instead of the dojo's address or nothing. The
   token is signed (`django.core.signing`, salt `conversations.reply`) and names the account, the
   dojo and the mail it answers. A beat job reads the replies mailbox and posts each reply as a
   message from that account in that dojo's chat, through the same service as the site, marked
   "By email" and showing "In reply to: <the mail's subject>". A reply to a group's announcing mail
   goes to the family's own family chat, quoting the group message, never into the group itself:
   nobody posts to other families by accident from their mailbox.
   - *Only the real sender:* the reply's `From` address must be the token's account's current email
     address, and the receiving server's `Authentication-Results` must show it passed DMARC (or SPF
     and DKIM); otherwise it's dropped and logged, never posted.
   - *Only the new text:* the quoted mail and the signature are cut off (a library such as
     `mail-parser-reply`, added to `requirements.in` with its `MAINTENANCE.md` row), at most 5,000
     characters, plain text only. Attachments aren't kept; the message says "1 attachment wasn't
     kept: send pictures and documents another way".
   - *No loops:* auto-replies (`Auto-Submitted`, `X-Autoreply`, `Precedence: bulk`, out-of-office
     subjects) are ignored, and the site never answers a reply by mail.
   - *The team* can answer by email too: a manager's mail about a new message has its own reply
     address, and the answer is posted as that manager, as long as they still manage the dojo. Not
     for a team whose role requires two-step login (`accounts.sign_in`): email can't prove the
     second step, so their mail says "Answer on the site" instead (open point 7).
   - *`Dojo.email` stays* the dojo's public contact address on its page; it's no longer where
     families' replies go.

### Notifications

9. **A mail announces a new message, and each person picks how often.** A new mail category,
   `MailCategory.MESSAGES` ("Messages from your dojo"), which can be switched off. On *Mail
   preferences* everyone (a family, a team member) chooses for messages: *Each new message* (the
   default), *Once a day* (one mail at 18:00 with every unread message, grouped by dojo and chat) or
   *Don't mail me* (they see the unread count on the site). Anyone can also mute one chat from its
   menu (a family its family chat or a group, a team member a team group); the chat itself keeps
   working.
   - *Each new message:* one mail per chat per `MESSAGES_MAIL_DELAY_MINUTES` (proposal: 10).
     Messages in a quick back-and-forth go in one mail: a task (`conversations.tasks.announce`,
     default queue, `countdown`) queues it through `send()` after the delay with every message still
     unread, and queues nothing when the family has read the chat by then (`send()` itself can't
     withdraw a queued mail).
   - *The mail* holds the dojo's name, the message text (open point 3), a link to the chat, and its
     own reply address (decision 8).
   - *The team sees whether the family was told.* Under each team message in a family chat: "Mailed at 10:52"
     (the announcing mail was sent), "Mail couldn't be delivered" (bounced or failed), "In tonight's
     summary" (the family gets a daily summary and it hasn't gone yet), "Not mailed" (the family
     switched message mail off or muted this dojo, or the address is blocked; the reason isn't
     shown), or nothing when the family read it before a mail was due. So the team can tell when a
     message needs another way to reach the family. It does show the team that a family switched
     message mail off; that's the price of the record, and the Mail preferences page says so next to
     the choice.
   - *In a group* the same line counts instead: "Mailed to 12 of 15 families · 2 not mailed · 1
     couldn't be delivered · read by 9", with *Details* listing the families per line, for the team
     only. Families in an open group see none of it.
   - *The team* gets the bell for every message from a family (family chats, and answers to a
     group, which land in family chats), which can't be switched off (`dojos.team.notify_managers`),
     and for a direct team chat. Team groups don't ring the bell; they show their unread count in
     the inbox and follow the member's mail choice. A family chat whose last message is a family's,
     unanswered after 48 hours, comes back under *Needs attention* on the dojo's dashboard.
   - The choice is stored like every mail choice, through `mailing.preferences.set_preference` (so
     the consent log records it), plus the frequency (`each` / `daily`), which isn't consent.

### Content, status, safeguarding

10. **Text only.** No attachments or pictures (no upload handling, no image of a child sent around),
    at most 5,000 characters, and links shown as text, never clickable. Under the box: "Don't write
    health details here: put allergies and medical notes on your child's page, where only the
    champion sees them." A message is shown exactly as written, never translated; the site around it
    follows the reader's language.
11. **Status and reading.** A family chat *needs an answer* while its last message is the family's,
    and is *done* when the team marks it so; any new message from the family makes it need an
    answer again. Groups and team chats have no such status. "Read" is kept per person
    (`Participant.last_read_at`; a manager gets a participant row in a family chat or group the
    first time they open it, holding only that marker), so each team member's inbox shows what they
    haven't seen yet, the family sees "Read by the dojo" once any manager opened its chat, and a
    group shows how many have read a message (decision 9).
12. **Reporting to the organisation.** A family or a team member can report any chat they're in,
    a group or a team chat included (*Report to
    CoderDojo Belgium*, with a reason). The organisation sees reported chats, and only those, on a
    new page in the *Ninjas* area (`/manage/messages/reported/`): the messages and the mail tiles. Opening one writes an access entry in the audit log
    (`core.audit.log_access`). The organisation doesn't read chats otherwise; the Django admin can,
    for emergencies, through `LogAccessAdminMixin`.

### Privacy and code

13. **Privacy.**
    - *Classification:* `Participant.user`, `Conversation.title` (a group's name can name people)
      and `Message.body` are `personal`; a team member's
      authorship is `export=False` for the family's export (someone else) and in the team member's
      own export. The new `EmailMessage` index adds no field.
    - *Export:* `subjects` = the participant's account. A family's export holds its family chat with
      every message (the team's answers too: they're about the family), the team's messages in the
      groups it's in, and its own messages in open groups, never another family's; authors show as
      their team names. A team member's holds their own messages. The mails are already in the
      export (§16).
    - *Erasure:* erasing a family deletes its family chat, its participant rows and its own
      messages in open groups. Erasing a team member anonymises the author (`keep_visible`: the frozen
      team name stays) and removes them from every chat; a direct team chat whose other member is
      gone is deleted.
    - *Retention:* a new rule `messages` deletes a message `MESSAGES_RETENTION_DAYS` after it was
      written (proposal: 365, the same as a mail's content, so the chat's history fades evenly
      instead of messages outliving the mails around them), and a chat with nothing left in it; a session's groups go 90 days after the session (closed after
      30, decision 4). It
      goes in `DATA_MODEL.md` §16's table and in `docs/source/organisation/privacy.rst`. A reply by
      email is a message like any other; the raw mail isn't kept once it's posted.
    - *Audit log:* messages aren't recorded (like mail, the content would sit in the log a second
      time); only the organisation reading a reported chat is.
14. **Where it lives.** A new domain app, `conversations` (not `messages`, which clashes with
    `django.contrib.messages`), in the domain layer of `[tool.importlinter]`. It reads
    `mailing.EmailMessage` for the timeline (the domain layer may use `mailing`); `mailing` never
    imports it, and gets the reply address through a hook `conversations` registers in its
    `AppConfig.ready()` (the same way as `mailing.template_users`). Every change goes through
    `conversations/services.py` (`write`, `post_email_reply`, `mark_read`, `mark_done`, `mute`,
    `report`, `create_group`, `add_members`, `invite`, `join`, `leave`, `sync_members`; `ConversationError` with a user-facing message), the same pattern as `dojos.team` and
    `events.registrations`; views and the mailbox job never create a `Message` themselves. The groups
    that follow something (the whole team, a session's team, a session's families) are kept in step
    by `sync_members`, called on commit from the places that change them (`dojos.team`,
    `events.registrations`, the event form's team), never by hand.
15. **Messages live in the account, as chat pages.** A family's chats (its family chats and its
    groups) are part of its account area
    (`/account/messages/`, next to its children, bookings and mail preferences), not a separate site
    section, and they read like a chat app: newest at the bottom, the family's own messages on the
    right and the dojo's on the left, the mails as tiles in between, the box to write in at the
    bottom. The dojo's inbox uses the same thread in its admin area, with the team's own chats beside the
    families'. An open chat updates live over
    the Channels setup the bells already use. Someone who is both a parent and on a dojo's team sees
    their own family's chats in their account and the dojo's in the dojo's admin area, never mixed.

## Model

```mermaid
erDiagram
    DOJO ||--o{ CONVERSATION : "has"
    EVENT |o--o{ CONVERSATION : "a session's group"
    CONVERSATION ||--o{ PARTICIPANT : "who's in it"
    USER ||--o{ PARTICIPANT : ""
    CONVERSATION ||--o{ MESSAGE : "holds"
    USER |o--o{ MESSAGE : "author (null after erasure)"
    NINJA |o--o{ MESSAGE : "about (family chats only)"
    EVENT |o--o{ MESSAGE : "about (optional)"
    MESSAGE |o--o{ MESSAGE : "a family's answer to a group message"
    EMAIL_MESSAGE |o--o{ MESSAGE : "answers (a reply by email)"
    MESSAGE ||--o{ DELIVERY : "who was told"
    EMAIL_MESSAGE |o--o{ DELIVERY : "the mail that told them"
    USER ||--o{ DELIVERY : ""
    USER ||--o| MESSAGE_MAIL_SETTING : "how often"
    DOJO |o--o{ EMAIL_MESSAGE : "shown in that dojo's family chats"
    CONVERSATION {
        int dojo FK
        string kind "family | announcement | open_group | team_group | direct"
        string title "groups only, max 80"
        string follows "manual | dojo_team | session_team | session_families"
        int event FK "nullable, the session a group follows"
        bool needs_answer "family chats: the family wrote last"
        datetime closed_at "nullable: read-only from then on"
        int created_by FK "nullable"
        datetime created_at
        datetime last_message_at "indexed: inbox order"
        datetime reported_at "nullable"
        string report_reason
        int reported_by FK "nullable"
    }
    PARTICIPANT {
        int conversation FK
        int user FK "unique with conversation"
        string side "family | team"
        string status "invited | joined | declined | left"
        string source "the follow rule, picked, or a manager reading"
        bool muted
        datetime last_read_at "nullable"
        datetime joined_at
        datetime left_at "nullable"
    }
    MESSAGE {
        int conversation FK
        int author FK "nullable, SET_NULL"
        string side "family | team"
        string author_name "team name or first name, frozen at sending"
        text body "max 5000"
        int about_ninja FK "nullable"
        int about_event FK "nullable"
        int answers FK "nullable: the group message a family answered privately"
        bool by_email "posted from a reply by email"
        int in_reply_to_mail FK "nullable, the EmailMessage answered"
        int attachments_dropped "a reply's attachments, not kept"
        datetime created_at "indexed: timeline, retention"
    }
    DELIVERY {
        int message FK
        int user FK "a recipient"
        int mail FK "nullable: the EmailMessage that told them"
        datetime created_at
    }
    MESSAGE_MAIL_SETTING {
        int user FK "unique"
        string frequency "each | daily"
    }
    EMAIL_MESSAGE {
        int user FK
        int dojo FK "now set on every mail about a dojo"
        string category
        string subject
        text body
        string status
        datetime sent_at
    }
```

- **A family chat** has exactly one family participant (unique per dojo and family, a constraint on
  the service's side since `Participant` holds it); the team reads it by role, getting a participant
  row only for its read marker. **A group's** family participants are `joined` (announcement groups
  add them straight away, open groups only after *Join*); the team reads every group with families
  by role as well. **Team groups and direct chats** have only `team` participants, and only they
  can open them: a manager who isn't a member gets a 404 like anyone else.
- The service checks: every family participant is an active adult of the dojo's families
  (decision 3), every team participant an active champion or mentor; `about_ninja` is one of the
  family's children and only in a family chat; `about_event` belongs to the dojo; a direct chat has
  exactly two members; the token of a reply by email names this account and dojo.
- **Delivery:** one row per recipient of a team message who
  had to be told (in a family chat, the family; in a group, each family), pointing at the mail that
  told them once it's queued. "Mailed", "Not mailed", "couldn't be delivered" are read from that
  mail's status, so a bounce found later changes what the team sees; a row without a mail while
  the recipient is on the daily summary is "In tonight's summary". Team members' own deliveries
  aren't recorded (nobody shows them).
- **The timeline** of a family chat is two queries per page, each limited to 50 before the cursor
  (the oldest item shown): the chat's messages, and the account's mails for that dojo in the shown
  categories, merged by time in Python. The mail query needs a new index on `EmailMessage (user,
  dojo, created_at)`, the biggest table (`CAPACITY.md`): adding it is a migration to time on a copy
  of production first. Group and team timelines are messages only.
- Unread counts are one query per page (`last_message_at > last_read_at`, or no participant row for
  a manager). Mails don't count as unread: the family already got them in its mailbox. The nav's
  unread badge for families goes through `accounts/navigation.py` (cached per account), so
  `services.write` clears that cache for the recipients; a big group clears it in one call per
  recipient on commit.
- `MESSAGE_MAIL_SETTING` holds only the frequency; whether message mail is on at all is the
  `messages` category's `MailPreference`, as for every category.
- Small tables, but groups multiply deliveries: a busy dojo with a weekly session group of 30
  families and a few messages a week gives a few thousand `Delivery` rows a year.
  `monitoring/capacity.py` gets rows per year (proposal: 60 chats, 400 messages and 4,000
  deliveries per dojo per year).

## Screens

### The chat page (shared by both sides)

One set of partials (`conversations/partials/_thread.html`, `_message.html`, `_mail_tile.html`,
`_compose.html`), included by the family's page and the dojo's, so both look and behave the same.

- **Layout:** at the top a header with the chat's name (the dojo with its icon, the family's name
  and children for the team, a group's title with its member count, or the other team member) and a
  menu (*Members* for a group, *Mark as done* for a family chat, *Mute*, *Leave* for a group,
  *Report*). In the middle the timeline. At the bottom the box to write in,
  kept in view (`position: sticky`), with an optional *About* picker (a child, a session) and a
  *Send* button.
- **Messages as bubbles:** your own side on the right in the brand colour (`--primary` with
  `--on-primary` text), the other side on the left on `--surface-sunken`. On the team's side "your
  side" is the whole team: every team member's messages sit on the right, each with its author's
  name. In a team chat your own messages are on the right and each other member's on the left with
  their name; in an open group each family's messages show its first name. Each message shows its time, a small "By email" when it came in by mail, and its *about*
  card. A line marks each new day ("Today", "Yesterday", "Saturday 14 November", in the reader's
  language). Several messages in a row from the same person are grouped under one name. Under the
  family's last message: "Read by the dojo" once a manager has opened it; under the team's last
  message, "Read" once the family has.
- **Mails as tiles,** centred between the bubbles, narrower and outlined, never in a bubble colour:
  an envelope icon, the kind ("Booking confirmed", "Reminder", "News from Dojo Ghent", "Session
  changed"), the subject, the time and, when it didn't arrive, "Couldn't be delivered". Nothing to
  open. A message answering a mail by email shows "In reply to: <subject>" and links to that tile.
- **Under the team's messages** (on the team's side only): whether the family was told by mail, or
  the counts in a group (decision 9), in small text after the time.
- **In an announcement group** a family sees the team's messages without a box at the bottom; each
  message has *Answer privately*, which opens the family's own chat with that message quoted
  (`Message.answers`). The team sees those answers in the family chats, and on the group message as
  "3 answers", each linking to its family chat.
- **An invitation to an open group** is a card in the family chat ("Dojo Ghent invites you to
  *Saturday Scratch parents*: 8 families have joined. Families in the group see your first name.")
  with *Join* and *No thanks*.
- **Opening a chat** shows the newest 50 items, scrolled to the bottom (`CoderDojo.initChat` in
  `bundle.js`: viewport logic, which htmx can't do). *Show earlier* at the top loads the previous 50
  over htmx (`hx-swap="afterbegin"`), keeping the scroll position.
- **Writing:** the box grows with its text up to a few lines; *Send* (or Ctrl/⌘+Enter) posts over
  htmx, the new bubble is added at the bottom and the box empties; Enter alone is a new line, as in
  the messages on a phone. A message that's refused (empty, too long, the daily limit, the chat is
  reported) shows its error under the box and keeps the text.
- **Live:** `conversations.consumers.ConversationConsumer` at `/ws/conversations/<id>/`, the same
  pattern as the bells (`AllowedHostsOriginValidator(AuthMiddlewareStack(...))`, the check at
  `connect()`: a joined participant, or, for a chat with families, an active manager of its dojo
  with `MESSAGE_FAMILIES`; a team member always also meets the sign-in requirement; anyone else's
  socket is closed). `services.write` and
  `services.post_email_reply` send the chat's group an event, and the consumer pushes the new
  bubble rendered for that reader as an `hx-swap-oob="beforeend:#chat-log"` fragment, which
  `htmx-ext-ws` adds without client-side code; a message pushed to an open chat counts as read. New
  mails aren't pushed live; they show on the next load. The family's page shell loads `htmx-ext-ws`
  on these pages only. Without a connection (Redis down, the socket refused) the page still works:
  a reload shows the new messages.
- **Accessibility (WCAG 2.2 AA, `CODING_STANDARDS.md`):** the timeline is a list in `role="log"`
  (`aria-live="polite"`, so a screen reader reads a new answer out); each item says in text who
  wrote it, or that it's a mail, and when ("You", "Anna, Dojo Ghent", "Mail from Dojo Ghent"), not
  only by its side, shape or colour; the heading order stays page → chat; buttons are at least
  24 px; at 320 px wide the bubbles take the full width with a margin on the other side, and the
  page doesn't scroll sideways. Without JavaScript, *Send* is a plain POST that redirects back to
  the chat's newest item (`#latest`), and *Show earlier* is a link with `?before=<cursor>`.
- Message text is shown as plain text (escaped, line breaks kept with `linebreaksbr`); links are
  shown but not made clickable (decision 10).

### Family: the account area

- **Messages** in the account menu and on the account page (`account_home`), with a badge of chats
  with unread messages (through `accounts/navigation.py`, cleared by `services.write` for the
  family). The account page shows a *Messages* card at the top while something is unread: the
  dojos with unread messages, the start of the last message and its time.
- **`/account/messages/`**: the list of chats, like a chat app's list: one family chat per dojo and
  each group the family is in, with the dojo's icon (or the group's title under the dojo's name), the
  start of the last message (or the last mail's subject), its time, and an unread dot; unread first,
  then newest. Every dojo the family belongs to is listed, even before anyone wrote: its chat
  already holds the mails. On a wide screen the list and the open chat sit side by side (two panes;
  the list is a `<nav>` with its own heading); on a phone the list is its own page and the chat
  opens full screen with a back link.
- **`/account/messages/<dojo_id>/`**: the chat with that dojo, created on the first message. Like
  every family page it's scoped to `request.user`: a dojo the family can't write to (not public, an
  organisation dojo in phase 1) gives a 404. `?ninja=<id>&event=<id>` fills in the *About* picker:
  that's what *Message this dojo* on the dojo's page, a child's card and a booking link to. Logged
  out, the dojo's page offers the contact form instead (open point 2).
- **`/account/messages/groups/<id>/`**: a group the family is in (joined), the same chat page.
- **Mail preferences** (`/account/mail/`) gets *Messages from your dojos*: each new message / once a
  day / don't mail me.
- A ninja's own login has no *Messages* link, and these URLs 404 for it (decision 2).

### Dojo admin area

- *Messages* in the sidebar, with a count of family chats that need an answer plus unread team
  chats; the same two-pane list and chat page inside `dojos/_admin_base.html`
  (`/dojos/<id>/messages/`). The list has two tabs:
  - **Families:** family chats with at least one message (not every family) and the groups with
    families; filters *needs an answer* / *done* / *groups* / all; search by family or child name.
  - **Team:** the whole-team group (always first), the session team groups of upcoming sessions,
    the groups the member is in and their direct chats.
- **New chat** (a button above the list): *A family* (pick a child or a family of the dojo), *A
  group of families* (a title, announcement or open, and children picked from the Members list or
  a session's bookings), *A team group* (a title and team members) or *A team member* (direct).
- *Message the family* on the Members page, the attendance rows and the session's registrations
  opens that family's chat with the *About* card filled in. A session's page has *Message the
  session's families* (its announcement group, created on first use, following the bookings, with
  or without the waiting list) and *Message the session's team* (its team group, following
  `Event.team`).
- *Members* of a group (from the chat's menu): who's in it, who was invited, who left; for groups
  someone picked, *Add* and *Remove*.
- Families' addresses are never shown, as with the dojo's mail.

### Organisation

- *Reported messages* (*Ninjas* area): the list of reported chats and the same chat page, read-only
  (no box), with the report's reason and who reported it.

## Replies by email: how it runs

- **The mailbox:** a separate replies mailbox at Level27 that takes plus-addressing
  (`MESSAGES_REPLY_ADDRESS`, e.g. `reply+{token}@…`; empty = feature off, mails keep today's
  `Reply-To`). In the devcontainer, Mailpit's POP3 like the bounce mailbox, and a DEBUG-only
  `manage.py simulate_reply <mail id> "text"` like `simulate_bounce`.
- **The job:** `conversations.tasks.process_replies` (beat every 2 minutes, `periodic`, off while
  the mailbox isn't set) reads new messages with `mailing/bounce.py`'s mailbox classes and
  `ProcessedImapMessage`, parses each one, and hands it to `services.post_email_reply`; a reply it
  can't use (bad token, wrong sender, failed check, empty after cutting the quote) is logged with
  its reason, counted for `/metrics/`, and left in the mailbox. Nothing is deleted from the mailbox
  by the job; the mailbox's own retention (proposal: 30 days) empties it.
- **The token** is short enough for a mail address (a signed `user:dojo:mail` triple, base64, no
  expiry: a family can answer a year-old reminder) and holds no personal data in clear.
- **Bounces stay separate:** the envelope sender is still the bounce mailbox, so a delivery failure
  never lands in the replies mailbox, and a reply never counts as a bounce.

## Phases

1. **Family chats.** The app, model, service and privacy declarations; `MESSAGE_FAMILIES`; *Message
   this dojo* (dojo page, child card, booking), the team answering, and *Message the family* (with
   the daily limit); the chat pages in the family's account area (with the account page's card and
   the menu badge) and the dojo's inbox in its admin area, both live over Channels
   (`ConversationConsumer`, tested with `TransactionTestCase` like the bells' consumers) and checked
   with `check_a11y.py`; the `messages` category, its frequency setting and per-chat mute, the
   delayed announcement and the daily summary, with their mail templates in en/nl/fr; whether each
   team message was mailed (`Delivery`); the bell and the dashboard's *Needs attention* row;
   reporting and the organisation's page; retention, export and erasure; tests (gating, the 404 for
   someone else's chat, a ninja login gets nothing, the limits, the mail delay and frequency, the
   consumer's access check, "Not mailed" for a family that switched message mail off); help-centre
   pages for families and teams in three languages.
2. **Team chats.** The whole-team group and the session team groups (kept in step with the
   memberships and `Event.team`), team groups someone picks, direct chats; the *Team* tab; tests that
   a manager who isn't a member can't open a team group or a direct chat, and that a member who
   leaves the team leaves its chats.
3. **Groups of families.** Announcement groups (picked, and a session's families following its
   bookings), answering privately into the family chat, the counts under group messages; then open
   groups with invitations, *Join* / *No thanks*, first names only, leaving. Tests that a family never
   sees another family in an announcement group, that an invited family sees nothing before it
   joins, and that a group never names a child.
4. **The mails in the family chat.** `dojo` on every mail about a dojo (`mailing/automated.py`), the
   `EmailMessage` index and the mail tiles (kind, subject, time, delivery). Tests that no page ever
   renders a mail's body and that `service` mail never shows.
5. **Answering by email.** The replies mailbox, the reply address on every mail that shows in a
   family chat and on every message announcement (a group's going to the family chat),
   `process_replies`, the sender and authentication checks, the quote cutting, the team's answers by
   email, `simulate_reply`; the new dependency in `requirements.in` and `MAINTENANCE.md`. Production
   needs the mailbox at Level27 first.

## Open points

1. **Co-guardians.** Does one parent's chat with a dojo show to the child's other guardians? The
   proposal says no: a family chat belongs to one account, and the mails in it are that account's
   own; separated parents (§27) are the reason to be careful. When the team picks a child (for a
   message or a group), every responsible guardian (`RESPONSIBLE_RELATIONS`) is reached, each in
   their own chat. Confirm both.
2. **The contact form (PR #65).** Proposal: merge it for visitors who aren't logged in, and send
   logged-in visitors to the chat instead. With phase 3, a visitor's message could become a chat
   tied to their address, answered by email without an account. Or drop the anonymous form and ask
   visitors to make an account first, which is simpler but shuts out someone just asking.
3. **The message text in the announcing mail.** With it, families read and answer by email without
   logging in, which phase 3 builds on; without it, the mail holds no personal content and the site
   is the only place to read it. The proposal includes it; the mail's content is cleared after a
   year either way.
4. **The numbers:** 20 families a day the team reaches first, 60 families in a picked group, 365 days for a message (the same as
   a mail's content), 10 minutes before a message is announced, 18:00 for the daily summary.
5. **Organisation dojos** (CoderDojo Girlz, Coolest Projects): leave them out of phase 1, or let
   families message their team too? Their mails would then show up in a chat as well.
6. **Mentors or only the champion?** The proposal gives `MESSAGE_FAMILIES` to both.
7. **The team answering by email** when the sign-in policy asks two-step login of their role. The
   proposal refuses it then (email can't prove the second step). The alternative is to allow it
   always, since the reply address itself is secret and the sender is checked.
8. **The authentication check on replies** depends on Level27's mail server adding an
   `Authentication-Results` header to incoming mail. To confirm with Level27 before phase 3; without
   it, only the sender address and the token's secrecy protect against someone posting as a family.
9. **Youth mentors in team chats.** They're on their sessions' teams (`Event.team`), so a session's
   team group would naturally include them. The proposal leaves them out until it's settled: they're
   children (ninja accounts) in a chat with adults, which is safer than a direct chat but still a
   chat parents can't see. Options: never; only the session team group, never a direct chat, with
   their guardians told; or only with their guardians' consent.
10. **Open family groups at all?** They're the only place families meet each other on the site.
    Announcement groups cover most needs (the team to many families, each answering privately). The
    proposal keeps open groups, behind an invitation each family accepts, as the second half of
    phase 3; dropping them keeps the rule "families never see each other" absolute.
11. **What an open group shows of a family:** the account's first name only (the proposal), or the
    first name with "parent of <child's first name>", which helps families who know each other's
    children but names a child to other families.
