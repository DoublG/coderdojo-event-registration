# 32. Chat: a dojo with its families and its team (phase 1 built)

> Split out of [`DATA_MODEL.md`](DATA_MODEL.md) like §11, §25, §30 and §31. Written 1 December 2026
> for review before anything is built, and revised four times the same day after review: one chat
> per dojo and family with the mails in it as tiles, answering mails by email, mail notifications
> per person, group chats and team chats, and finally **a chat app that works like WhatsApp or
> Signal for families and like Slack for the dojo's team**, then without direct messages or family
> groups: families talk only with the dojo, never with each other; and last, the dojo's team gets
> every tool a team chat has (direct messages, threads, polls, scheduled sending). Everything below
> is a proposal until
> the open points at the end are settled.

## What it's for

Chat is how a dojo talks to specific people: one family, a group of families (the families of a
session, the parents of a Scratch group), all its families at once for a quick announcement, and
its own team (the whole team, a session's team, a few mentors, one mentor to another). **Families
talk only with the dojo, never with each other**: no family can message another family or one team
member on their own, and families never see other families. **The team gets every tool a team chat
has** (channels, direct messages, threads, polls, files, scheduled sending), because running a dojo
on Saturday mornings with volunteers needs quick, easy coordination.
Today all of it happens outside the site: by email, one way, or in WhatsApp groups that a volunteer
set up with their own phone number, where every parent sees every other parent's number and nobody
can hand the group over when that volunteer leaves.

This feature builds **the chat people already know, inside the site**: a list of chats with unread
badges, bubbles, ticks, quoted replies, reactions, announcement groups, team channels, mute, search
and notifications on the phone. Each dojo is a **space** (Slack's workspace, WhatsApp's community) with its channels
and chats. What's different from WhatsApp is on purpose, and the plan says why each time: nobody
sees anyone's phone number or address, every chat with a family is read by the dojo's whole team,
children aren't in it, nobody can message another person directly, families never see each other,
and the messages follow the site's privacy rules.

A family's own chat with a dojo also shows **a tile for every mail the family got about that dojo**
(bookings, reminders, the dojo's news, session changes), and under each team message whether the
family was told, so both sides can see what went out and whether it arrived. A family can **answer
any of those mails by email** and the answer lands in the chat.

## How it should feel: WhatsApp, Signal, Slack

| What people know | Where it comes from | In the dojo's chat |
|---|---|---|
| A list of chats, unread badges, newest first, pinned chats on top, archived chats out of the way | WhatsApp, Signal | The chat list, per person, with pin and archive |
| A business account you message | WhatsApp Business | A family's **dojo chat**: the family writes to "Dojo Ghent", the whole team answers as the dojo, each answer signed with its author's name |
| A community with an announcement group everyone is in | WhatsApp Communities | Each dojo's **Announcements** channel: every family of the dojo, only the team posts |
| A group where only admins can send | WhatsApp | **Announcement groups** (a session's families, picked families): families read and answer privately |
| A workspace with channels and direct messages | Slack | The dojo's **team space**: `#team`, a channel per upcoming session's team, channels the team makes, direct messages and small group DMs between team members (decision 20) |
| Direct messages between people | all three | **Within the team only.** A family never gets a direct line to another family or to one volunteer: it talks with the dojo (decision 2) |
| A normal group where everyone talks | WhatsApp, Signal | **Only for the team** (team channels and group DMs); families are never in a group with other families who can post |
| Polls ("who can come Saturday?") | WhatsApp, Slack | In team chats (decision 20) |
| Schedule a message to send later | Slack, WhatsApp | Everywhere the team posts, Announcements too (decision 20) |
| Ticks: sent ✓, delivered ✓✓, read (blue) | WhatsApp, Signal | The same ticks, and "read by 9 of 15" in a group |
| Swipe or long-press: reply (quote), react, copy, edit, delete for everyone | WhatsApp, Signal | The same actions, with limits (decision 10) |
| "Anna is typing…" | all three | In chats of up to 20 people |
| @mentions that notify even when muted, `@channel` for everyone | Slack, WhatsApp | In team chats (decision 20) |
| Mute for 8 hours / a week / always | WhatsApp, Signal | The same |
| Notifications on the phone | all three | Web Push, after installing the site as an app (phase 6), with mail as the fallback |
| Search in a chat and across chats | all three | The same, within what you can read |
| Photos and files | all three | Team channels only, never in chats with families (decision 11) |
| Threads under a message | Slack | In team chats (decision 20); quoted replies everywhere |
| End-to-end encryption, disappearing messages | Signal, WhatsApp | **Not possible here by design**: the team's shared reading, reporting to the organisation and the data export need the server to read messages (decision 14) |
| Online status, "last seen" | WhatsApp | **Never**: volunteers and parents don't owe anyone their presence |
| Phone numbers as identity, contact lists | WhatsApp, Signal | **Never**: the site's accounts are the identity; nobody's number or address is shown |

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
  own, outside the site.
- **The contact form on a dojo's page** (PR #65, `dojos/contact.py`, not merged): a visitor's message
  becomes one mail per active champion and mentor, with the visitor as `Reply-To`. The team answers
  from their own mailbox, which hands the family a volunteer's private address.
- **Every mail is already a row** (`mailing.EmailMessage`: account, category, template, subject,
  body, status, `sent_at`, `bounced_at`, and a `dojo`). But only the dojo's news and the session
  notices set `dojo` today: the booking, waiting-list and reminder mails go through
  `mailing.automated._queue`'s callers without it. The field only mutes `dojo_news`, so setting it
  on the others changes nothing about who gets them. A mail's subject and body are cleared after
  `MAIL_CONTENT_RETENTION_DAYS` (365); the row stays.
- **Mail bodies hold the family's own links**: every mail in a category people can switch off carries
  a signed unsubscribe link that never expires (`mailing.services.unsubscribe_url`), so the dojo's
  team must never see the body of a mail a family got.
- **Live updates** already run over Django Channels and Redis for the notification bells
  (`notifications/consumers.py`, `htmx-ext-ws`), with the access check at `connect()`. Chat reuses
  that setup.
- **No phone notifications exist**: the site has no web-app manifest, no service worker and no push
  library. The Content-Security-Policy has no `worker-src` or `manifest-src` yet.
- **Uploads** go through `core/uploads.py` (size and pixel limits, metadata stripped), and sensitive
  files through private storage with a permission-checked view (`applications.storage`).
- **Who is "a family of the dojo"** already has one definition, `mailing/dojo_families.py`: a child's
  home dojo, or a visit in the last `MAILING_DOJO_NEWS_ACTIVE_DAYS`.
- **Inbound mail**: the site already reads one mailbox, the bounce mailbox, over IMAP or POP3
  (`mailing/bounce.py`). Replies by email reuse that reader on a second mailbox.

## Proposed decisions

### The spaces and the chats in them

1. **One chat app, one space per dojo.** A person's chats are one app at `/chat/`, whatever their
   role: a parent with children at two dojos, a mentor who is also a parent, a champion. Each dojo
   they belong to is a space, picked from a column of dojo icons (Slack's workspace switcher); on a
   phone, the chat list shows every space's chats together with the dojo's icon on each (WhatsApp's
   list), filterable by dojo. The account page and the dojo's admin sidebar both link to it with
   their unread counts.
2. **What's in a dojo's space.** Every chat belongs to one dojo:

   | Chat | Who's in it | Who reads it | Who can post | Families see each other? |
   |---|---|---|---|---|
   | **Dojo chat** | one family account and the dojo | the whole team and that family | both | — |
   | **Announcements** | the dojo's families (its home-dojo children's, and those with a child who signed up for one of its sessions; they stay until they remove the chat, a new sign-up brings it back) and the team | everyone in it; families don't see the member list | the team | no; answers go privately to the family's dojo chat |
   | **Announcement group** | a session's families (kept in step with its bookings) or families the team picked, and the team | as above | the team | no; answers go privately |
   | **Team channel** | `#team` (the whole team, kept in step), a session's team (kept in step with `Event.team`), or members someone picked | its members | its members | no families |
   | **Direct message** | two team members, or a small group of them (up to 8) | its members | its members | no families |

   - *The shared inbox:* every chat with a family in it is read by the whole team (the champion and
     the mentors), never by one volunteer alone. A mentor who leaves takes nothing with them, a new
     champion sees the history, and there's no private channel between one adult volunteer and a
     family or a child. For the family, "the dojo" is the contact; each team message shows who wrote
     it (`User.team_name`).
   - *Team chats are private to their members,* like a team's Slack: channels and direct messages
     between adults on the team only (decision 4), with every tool of decision 20.
   - *Families talk only with the dojo.* No direct message between families, and none between a
     family and one team member: a family's line is always its dojo chat, read by the whole team.
     Families never see another family: no member lists, no family group, and in Announcements and
     announcement groups only the team posts.
   - *A person on both sides:* a mentor who is also a parent at their own dojo sees their family's
     dojo chat in the family section and the dojo's inbox in the team section. In their own family's
     chat they're the family: they can't answer it as the team.
3. **Group admins are the team.** Every active champion and mentor of the dojo is an admin of its
   chats with families (they can add and remove families, pin a message, change the name and
   description, close the group). In a team channel, its creator and the champion are admins; the
   kept-in-step channels have no manual members. A family is never an admin and never posts in a
   group.
4. **Children are never in a chat.** A ninja's own login has no chat app and gets no message
   notifications. Youth mentors (ninja accounts) are in no chat in the first phases, also not their
   session's team channel, even though they're on its team (open point 9). Whatever is decided
   there, a youth mentor is never in a direct message: no one-to-one chat between an adult and a
   child.
5. **Who can do what.**
   - *Team:* a new capability `MESSAGE_FAMILIES` in `dojos.access` (champion and mentors) for every
     chat with families: answering, writing to a family first, posting to Announcements, making and
     running groups. Team channels and direct messages need only an active champion or mentor
     membership. Restricting families to the champion is removing one entry.
   - *Family:* any active adult account can open a dojo chat with an **active, public** dojo
     (`Dojo.objects.public()`); no organisation dojo in phase 1. A parent asking a dojo before the
     first visit is exactly the case to support. A family never makes a group.
   - *Which families the team can reach:* only families of that dojo (the `dojo_families`
     definition, plus families with a place or a waiting-list spot at one of its sessions).
   - *Picking families by their children:* pickers list children ("Emma", "the Saturday Scratch
     group") and reach every responsible guardian (`RESPONSIBLE_RELATIONS`) of each child, each in
     their own account (open point 1).
6. **Announcements and the dojo's news.** The Announcements channel is the quick, everyday "doors
   open at 13:30, bring your charger" to every family. The dojo's news by mail (§25) stays for the
   real newsletter, with its consent rules and monthly limit, and §31 for official session changes;
   both show up in each family's dojo chat as tiles. Because Announcements reaches every family
   without asking, its notifications follow the family's `dojo_news` choice and its dojo mute (a
   family that switched the dojo's news off sees posts in the app but gets no mail or push for them),
   and the team can post at most `MESSAGES_ANNOUNCEMENTS_PER_DAY` (proposal: 3) a day there.
7. **Groups.**
   - *Size:* at most `MESSAGES_GROUP_MAX` (proposal: 60) families in a picked group; Announcements and
     a session's groups follow their source.
   - *Reaching families who haven't heard from the team:* the team can add at most
     `MESSAGES_TEAM_FIRST_PER_DAY` (proposal: 20) families a day to dojo chats and picked groups that
     haven't heard from it in the last 30 days. A session's groups and Announcements are exempt (the
     families belong there).
   - *Leaving:* a family can leave any announcement group (Announcements too) and mute any chat; a team member can
     leave a channel they were picked into, not `#team` or their session's.
   - *Groups that end:* a session's groups (families and team) close 30 days after the session
     (read-only, archived in the list), then go 90 days after it with their messages.
8. **A message can be about something.** In a dojo chat a message can point at one of the family's
   children and/or one of the dojo's sessions (`about_ninja`, `about_event`), shown as a small card
   above the bubble. In groups only a session, never a child (no child is named to other families).
   Starting points: *Message this dojo* on the dojo's page, a child's card and a booking; *Message the
   family* on the Members page, an attendance row and a session's registrations; *Message the
   session's families* and *Message the session's team* on a session's page.

### Messages: what you can do with them

9. **Ticks and reading.** A message shows ✓ when it's saved, ✓✓ when it reached the recipient (shown
   live in the app, or notified by push or mail), and blue ✓✓ when read. In a group the ticks
   summarise ("read by 9 of 15"), and the team (only the team) can open *Info* on its own message to
   see who read it and who was told how (decision 15). Read state is per person
   (`Participant.last_read_at`). Read receipts can't be switched off: the team needs to know a family
   saw a message about their child (open point 11).
10. **Actions on a message** (long-press on a phone, a hover menu on a computer):
    - *Reply:* quotes the message above yours (`Message.reply_to`), tapping the quote jumps to it.
      In Announcements and announcement groups a family's *Reply* is *Reply privately*: it opens the
      family's dojo chat with the quote.
    - *React* with one of six emoji (👍 ❤️ 😂 😮 😢 🙏), one per person per message, shown with
      counts; in a group the team sees who reacted, families see only counts.
    - *Copy*, and *Report* (decision 13).
    - *Edit* your own message within 15 minutes; it then shows "edited", and only the new text is
      kept.
    - *Delete for everyone* your own message within 24 hours; it shows "This message was deleted"
      and its text is gone from the database at once. A team admin can delete any message in a chat
      with families at any time (a family writing something that shouldn't stay); it then shows
      "Removed by the dojo".
    - *Pin* (admins): one pinned message per chat, shown under the header.
    - *@mention* in team chats (decision 20).
    - *Typing:* "Anna is typing…" in chats of at most 20 people, sent live and never stored.
11. **Text, emoji and links; files only within the team.**
    - In every chat: text up to 5,000 characters, emoji, line breaks, and in team chats simple
      formatting (bold, italics, lists, code, as Slack's `*bold*` and `_italic_`). In chats with
      families links are made clickable only for the site's own pages (a session, a dojo); other
      links open after a "You're leaving the site" step, so a phishing link can't pose as the dojo.
      In team chats every link is clickable, with a preview for the site's own pages.
    - Under the box in chats with families: "Don't write health details here: put allergies and
      medical notes on your child's page, where only the champion sees them."
    - *Photos and files only in team chats* (PDF, JPEG, PNG, and office documents; `core/uploads.py`
      limits, metadata stripped, private storage, served by a view that checks the chat): the team
      shares a floor plan or a project sheet. Not in any chat with families, so no photo of a child is
      sent to families through the site (open point 10).
    - No voice notes, no video, no calls.
    - A message is shown exactly as written, never translated; the app around it follows the
      reader's language.
12. **Chat list and finding things.**
    - The list is newest first with unread counts; a person can **pin** up to three chats to the top
      and **archive** a chat (it comes back on a new message, like WhatsApp); per-chat **mute**: 8
      hours, a week or always.
    - **Search** in a chat, and across every chat the person can read, by text and author; never in
      chats they can't open, and never in mails.
    - **Chat info** (tap the header): the description, the pinned message, the members for whoever
      may see them (decision 2), *Mute*, *Leave*, *Report*, and for admins *Add families*, *Edit*,
      *Close the group*.
13. **Reporting to the organisation, and its chat log.** Anyone can report a message or a chat
    they're in, with a reason. The organisation sees reported chats on a page in the *Ninjas* area
    (`/manage/chats/reported/`), read-only, with mail tiles but never a mail's body. Opening one
    writes an access entry in the audit log (`core.audit.log_access`).
    *Changed 8 December 2026:* the organisation also reads every chat between a dojo and families or
    visitors (dojo chats, visitor chats, Announcements and announcement groups) on the *Chat log*
    (`/manage/chats/`, `/manage/chats/<id>/`, the Communication area next to the mail log,
    `conversations.manage.chat_log`), read-only, as the team sees it (with whether the family was
    told); every opening is an access entry in the audit log. Never the team's own chats (channels,
    direct messages, `Conversation.TEAM_KINDS`): those are a 404 there, and only the Django admin
    reads them, for emergencies, through `LogAccessAdminMixin` (unless one is reported). It was
    "reported chats only" before; the family's chat info, the report form, the dojo team's help
    page and the help centre now say the organisation can read a chat with families. A reported
    team chat shows its files by name only (`chat_file` serves members alone).
14. **Not end-to-end encrypted, on purpose.** Signal and WhatsApp encrypt so that only the two phones
    can read a message. Here the server has to read it: the whole team reads a family's chat,
    reports go to the organisation, a family's data export holds its messages, and retention deletes
    them. Messages travel over HTTPS and sit in the site's database like the rest of its data. The
    help pages say so plainly, so nobody mistakes it for Signal.

### Notifications

15. **Push on the phone, mail as the fallback, and each person picks.**
    - *Installing the site as an app* (phase 6): a web-app manifest and a service worker make "Add to
      home screen" open `/chat/` like an app, and **Web Push** (VAPID, `pywebpush`) sends "Dojo
      Ghent: Doors open at 13:30" to the phone, with the dojo's name and the start of the message.
      Push works on Android and desktop browsers, and on iPhone once the site is added to the home
      screen (iOS 16.4 or later). A `PushSubscription` per device, removed when the browser says
      it's gone (HTTP 404/410).
    - *Mail* for whoever has no push on any device: a new mail category, `MailCategory.MESSAGES`
      ("Messages from your dojo"), which can be switched off. On *Mail preferences* (and in the chat
      app's settings) each person chooses: *Each new message* (the default; one mail per chat per
      `MESSAGES_MAIL_DELAY_MINUTES` = 10, holding the messages still unread then and nothing when
      they were read in time; a task, `conversations.tasks.announce`, queues it through `send()`
      after the delay), *Once a day* (18:00, every unread message grouped by dojo and chat) or
      *Don't mail me*.
    - *Muted chats* send nothing (an @mention still does). Announcements follow the family's
      `dojo_news` choice (decision 6).
    - *The team sees whether a family was told:* under each team message in a dojo chat, "Mailed at
      10:52", "Pushed at 10:51", "Couldn't be delivered" (bounced), "In tonight's summary", "Not
      notified" (the family switched messages off or muted the chat; the reason isn't shown), or
      nothing when the family read it in time. In a group the same as counts ("told 12 of 15 · 2 not
      notified · 1 couldn't be delivered"), with *Info* listing the families, for the team only.
      This shows the team that a family switched notifications off; the settings page says so next
      to the choice.
    - *The bell* in the dojo's admin area rings for every message from a family (which can't be
      switched off, `dojos.team.notify_managers`); a dojo chat whose last message is a family's,
      unanswered after 48 hours, comes back under *Needs attention* on the dojo's dashboard.
    - The on/off choice is stored like every mail choice, through `mailing.preferences.set_preference`
      (the consent log records it); the frequency and mutes aren't consent and live with the chat
      app.

### The mails in the dojo chat, and answering by email

16. **Mails show up in the family's dojo chat as tiles** (never in a group): the dojo's news,
    session notices, booking confirmations, waiting-list mails, promotions and reminders, merged by
    time, so the family sees "Reminder: Saturday's session" and then its own question about it.
    - *A tile is a record, not the mail:* an envelope icon, the kind ("Booking confirmed",
      "Reminder", "News from Dojo Ghent", "Session changed"), the subject, when it was sent and
      "Couldn't be delivered" when it bounced. Both sides see the same tile and nobody can open the
      mail's text from the chat (the body holds the family's own links). After a year the subject is
      cleared with the mail's content; the tile shows only the kind and the date.
    - *Never a tile:* account and security mail (`service`), volunteer mail, the organisation's
      newsletter and campaigns, `suppressed` rows (they'd show the family's preferences), test mails,
      and the mails announcing chat messages (their delivery shows under the message, decision 15).
    - *Every mail about a dojo records it:* `mailing/automated.py` passes the session's dojo for the
      booking, waiting-list and reminder mails. Older mails have no dojo and aren't shown.
17. **Answering by email lands in the chat.** Every mail that shows up as a tile and every message
    announcement gets a reply address of its own, `reply+<token>@<replies domain>`, as `Reply-To`.
    The token is signed (`django.core.signing`, salt `conversations.reply`) and names the account,
    the dojo and the mail. A beat job reads the replies mailbox and posts each reply in the family's
    dojo chat (a reply to a group's announcement too: never into the group), marked "By email" with
    "In reply to: <subject>".
    - *Only the real sender:* the `From` address must be the token's account's current address and
      the receiving server's `Authentication-Results` must show it passed DMARC (or SPF and DKIM);
      otherwise it's dropped and logged.
    - *Only the new text:* the quote and signature are cut off (a library such as
      `mail-parser-reply`), at most 5,000 characters; attachments aren't kept ("1 attachment wasn't
      kept"). Auto-replies are ignored and the site never answers a reply by mail.
    - *The team* can answer a family by email too, as long as they still manage the dojo, except
      when their role requires two-step login (open point 7).
    - `Dojo.email` stays the dojo's public contact address; it's no longer where replies go.

### Privacy and code

18. **Privacy.**
    - *Classification:* `Participant.user`, `Conversation.title`/`description` (they can name people),
      `Message.body`, `Reaction`, `Attachment.file` and `PushSubscription` (an endpoint per device)
      are `personal`; a team member's authorship is `export=False` for a family's export.
    - *Export:* a family's export holds its dojo chats with every message and the team's messages
      in its announcement groups and Announcements, with its own reactions. A team member's holds their own messages and files.
    - *Erasure:* erasing a family deletes its dojo chats, participant rows, reactions and push
      subscriptions. Erasing a team member anonymises the author (`keep_visible`: the frozen team
      name stays) and removes them from every chat; a direct message left with one member is
      deleted.
    - *Retention:* a new rule `messages` deletes a message (with its reactions and files)
      `MESSAGES_RETENTION_DAYS` after it was written (proposal: 365, the same as a mail's content),
      and a chat with nothing left; a session's groups go 90 days after the session. It goes in
      `DATA_MODEL.md` §16's table and `docs/source/organisation/privacy.rst`. A deleted or edited
      message keeps no old text. A reply by email is a message like any other; the raw mail isn't
      kept.
    - *Audit log:* messages aren't recorded (the content would sit in the log a second time); an
      admin removing someone else's message is, without its text, and so is the organisation
      opening a chat (reported, or on its chat log).
19. **Where it lives.** A new domain app, `conversations` (not `messages`, which clashes with
    `django.contrib.messages`), in the domain layer of `[tool.importlinter]`. It reads
    `mailing.EmailMessage` for the tiles; `mailing` never imports it and gets the reply address
    through a hook `conversations` registers in its `AppConfig.ready()`. Every change goes through
    `conversations/services/` (a package by area; `write`, `edit`, `delete`, `react`, `pin`, `mark_read`, `mark_done`,
    `mute`, `archive`, `report`, `create_group`, `start_direct`, `add_members`, `leave`, `vote`,
    `schedule`, `cancel_scheduled`,
    `sync_members`, `post_email_reply`; `ConversationError` with a user-facing message); views,
    consumers and the mailbox job never write a model themselves. The chats that follow something
    (Announcements, `#team`, a session's team, a session's families) are kept in step by
    `sync_members`, called on commit from `dojos.team`, `events.registrations` and the event form's
    team.

### The team's toolkit

20. **Everything a team chat has, for the team.** In team channels and direct messages:
    - *Direct messages:* one team member to another, or a small group of up to 8 (Slack's group DM),
      started from *New chat* or from a person's name; adults on the team only, never a youth mentor
      (decision 4). They're the members' own, like any direct message: the champion can't read
      someone else's.
    - *Threads:* *Reply in thread* on any message in a team chat opens its replies beside the chat
      (Slack), so a channel stays readable when five people answer one question; the message shows
      "4 replies · last at 10:12", and a reply can also be sent to the channel. Followed threads
      (written in or mentioned) get their own *Threads* view with unread counts.
    - *Mentions:* `@Anna` notifies her even when the chat is muted; `@channel` notifies everyone in
      the channel (admins only in `#team`, so it stays rare).
    - *Polls:* a question with up to 10 options, one or several answers, anonymous or not, an end time;
      the result updates live. The Saturday question "who can come?" gets its own shortcut: *Who's
      available for <session>?* posts a poll with *Yes / Maybe / No* tied to the session, and its yes
      answers can be added to the session's team in one click (through the event form's team rules,
      never directly).
    - *Scheduled sending:* write now, send at a chosen time (*Send Saturday 08:30*); the team sees its
      scheduled messages and can edit or cancel them until they go. Allowed everywhere the team
      posts, Announcements and announcement groups included (the daily limits count on the day it
      goes out).
    - *Files and photos* (decision 11), *formatting* and *link previews*, *pinned messages* (up to
      three per team chat), *saved messages* (a personal bookmark list), and *search* with filters
      (in a chat, from a person, with files, in threads).
    - *Reminders on a message:* "Remind me in 1 hour / tomorrow / Friday evening" brings a message
      back as a notification.
    - *Not built:* voice and video calls, screen sharing, bots, outside integrations. Status messages
      and "away" don't exist either: no presence (the table above).

### Visitors without an account

21. **A visitor's message lands in the dojo's inbox** (replaces the contact form of PR #65, open
    point 2). Someone without an account who wants to ask a dojo something ("is there room for a
    9-year-old?") gets a short form behind *Message this dojo* (`/dojos/<id>/message/`): name, email
    address, message. Their message doesn't go to the champion's and mentors' own mailboxes, as #65
    did, but into the dojo's chat inbox as a **visitor chat**, so the whole team sees it, answers it
    in the chat and keeps the history, like any family's chat.
    - *No account for the visitor:* a visitor chat (`Conversation.kind` `visitor_chat`) holds the
      visitor's name, address and language instead of a family account, one per dojo and address.
      The team reads and answers it as a dojo chat (`MESSAGE_FAMILIES`), never about a child (the
      visitor has none here), with no mail tiles. A logged-in adult skips the form and goes to their
      own dojo chat.
    - *Confirmed from the mailbox first:* the form only keeps the message (`VisitorRequest`) and
      mails a link; the message reaches the dojo when the visitor presses the button on the link's
      page (a page with a button, so a mail scanner that opens links sends nothing). Unconfirmed
      requests go after 48 hours. This keeps spam, typos and someone else's address away from the
      team without a captcha or any third party.
    - *Answers by mail, both ways:* the team's answers are mailed to the visitor after the usual
      delay (`MESSAGES_MAIL_DELAY_MINUTES`, so a typo can still be fixed), with a reply address of
      their own (token kind `v`); the visitor's answer by email lands in the chat when it comes from
      the chat's address and passes the authentication check. Every answer mail has a link to stop
      the mails; writing again starts them again. The team sees "Mailed at …" under its answers.
    - *Limits:* 5 forms per client address and 3 per email address an hour (counted in the cache
      under a hash; the client address is the last `X-Forwarded-For` entry, what our own proxy saw),
      and `MESSAGES_VISITOR_CHATS_PER_DAY` (20) new visitor chats per dojo a day, counted on
      confirming, so forms alone can't use up a dojo's allowance (#65 counted every attempt).
    - *Blocking:* the team can block an address (*Block this address (spam)*): the chat turns
      read-only, nothing more from that address reaches the dojo, no answer still waiting is mailed,
      and the visitor isn't told (their form still says "check your mailbox"). It can be unblocked.
    - *Privacy:* the team sees the visitor's name and address (the visitor gave them to the dojo).
      The chat follows the `messages` rule (its messages go after a year, the empty chat after
      that); a person's export and erasure find it by email address (`Subject.EMAIL`); a
      `VisitorRequest` follows the `visitor_request` rule. The audit log records blocking, not the
      visitor's details.

## Model

```mermaid
erDiagram
    DOJO ||--o{ CONVERSATION : "has"
    EVENT |o--o{ CONVERSATION : "a session's chat"
    CONVERSATION ||--o{ PARTICIPANT : "who's in it"
    USER ||--o{ PARTICIPANT : ""
    CONVERSATION ||--o{ MESSAGE : "holds"
    CONVERSATION |o--o| MESSAGE : "pinned"
    USER |o--o{ MESSAGE : "author (null after erasure)"
    MESSAGE |o--o{ MESSAGE : "reply_to (quote)"
    NINJA |o--o{ MESSAGE : "about (dojo chats only)"
    EVENT |o--o{ MESSAGE : "about"
    EMAIL_MESSAGE |o--o{ MESSAGE : "answers (a reply by email)"
    MESSAGE ||--o{ REACTION : ""
    USER ||--o{ REACTION : ""
    MESSAGE ||--o{ MENTION : ""
    USER ||--o{ MENTION : ""
    MESSAGE ||--o{ ATTACHMENT : "team chats only"
    MESSAGE |o--o{ MESSAGE : "thread_root (team chats)"
    MESSAGE ||--o| POLL : "team chats"
    POLL ||--|{ POLL_OPTION : ""
    POLL_OPTION ||--o{ POLL_VOTE : ""
    USER ||--o{ POLL_VOTE : ""
    USER ||--o{ SAVED_MESSAGE : "bookmarks and reminders"
    MESSAGE ||--o{ SAVED_MESSAGE : ""
    MESSAGE ||--o{ DELIVERY : "who was told, how"
    EMAIL_MESSAGE |o--o{ DELIVERY : "the mail that told them"
    USER ||--o{ DELIVERY : ""
    USER ||--o{ PUSH_SUBSCRIPTION : "one per device"
    USER ||--o| CHAT_SETTINGS : "how often by mail"
    DOJO ||--o{ VISITOR_REQUEST : "waiting for confirmation"
    DOJO |o--o{ EMAIL_MESSAGE : "tiles in that dojo's chats"
    CONVERSATION {
        int dojo FK
        string kind "dojo_chat | announcements | announcement_group | team_channel | direct"
        string title "groups and channels, max 80"
        string description "max 500"
        string follows "manual | dojo_families | dojo_team | session_team | session_families"
        int event FK "nullable, the session it follows"
        int pinned_message FK "nullable"
        bool needs_answer "dojo chats: the family wrote last"
        datetime closed_at "nullable: read-only from then on"
        int created_by FK "nullable"
        datetime created_at
        datetime last_message_at "indexed: chat list order"
        datetime reported_at "nullable"
        string report_reason
        int reported_by FK "nullable"
        string visitor_name "visitor chats"
        string visitor_email "visitor chats, nullable: unique with dojo and kind"
        string visitor_language
        datetime visitor_blocked_at "nullable"
        datetime visitor_stopped_at "nullable"
    }
    VISITOR_REQUEST {
        int dojo FK
        string name
        string email
        string language
        text body
        string token_hash "SHA-256 of the link's token"
        datetime created_at "deleted after 48 hours"
    }
    PARTICIPANT {
        int conversation FK
        int user FK "unique with conversation"
        string side "family | team"
        string status "joined | left"
        bool is_admin
        datetime muted_until "nullable; far future = always"
        bool pinned
        bool archived
        datetime last_read_at "nullable"
        datetime joined_at
        datetime left_at "nullable"
    }
    MESSAGE {
        int conversation FK
        int author FK "nullable, SET_NULL"
        string side "family | team"
        string author_name "team name, or the family account's name, frozen at sending"
        text body "max 5000; emptied on delete"
        int reply_to FK "nullable: the quoted message"
        int thread_root FK "nullable: the message whose thread this is in (team chats)"
        bool also_to_channel "a thread reply also shown in the chat"
        datetime send_at "nullable: scheduled, not shown before then"
        int about_ninja FK "nullable"
        int about_event FK "nullable"
        bool by_email
        int in_reply_to_mail FK "nullable"
        int attachments_dropped
        datetime edited_at "nullable"
        datetime deleted_at "nullable"
        string deleted_by "author | dojo"
        datetime created_at "indexed: timeline, retention"
    }
    REACTION {
        int message FK
        int user FK "unique with message"
        string emoji "one of six"
    }
    MENTION {
        int message FK
        int user FK
    }
    ATTACHMENT {
        int message FK
        file file "private storage"
        string name
        int size
    }
    DELIVERY {
        int message FK
        int user FK "a recipient; null for a visitor chat's visitor"
        string channel "live | push | mail | none"
        int mail FK "nullable: the EmailMessage that told them"
        datetime delivered_at "nullable"
    }
    PUSH_SUBSCRIPTION {
        int user FK
        string endpoint
        string endpoint_hash "unique: SHA-256 of endpoint"
        string keys "p256dh, auth"
        string device_label "e.g. Firefox on Android"
        datetime created_at
        datetime last_used_at
    }
    POLL {
        int message FK "unique"
        string question
        bool multiple
        bool anonymous
        int event FK "nullable: an availability poll for a session"
        datetime closes_at "nullable"
    }
    POLL_OPTION {
        int poll FK
        string text
        int position
    }
    POLL_VOTE {
        int option FK
        int user FK "unique with option"
    }
    SAVED_MESSAGE {
        int user FK
        int message FK "unique with user"
        datetime remind_at "nullable"
    }
    CHAT_SETTINGS {
        int user FK "unique"
        string mail_frequency "each | daily"
    }
```

- **Who reads what** (decision 2) is checked in one place, `conversations.access.can_read(user,
  conversation)` and `can_post`, used by every view, the consumer and search: a joined participant;
  or, for any chat with families, an active manager of its dojo with `MESSAGE_FAMILIES` who meets the
  sign-in requirement (they get a participant row on first open, for their read marker, pins and
  mutes). A team channel or a direct message is its members' only: anyone else gets a 404, the
  champion too. A direct message has only `team` participants: `start_direct` refuses a family or a
  youth mentor, so the service has no way to make a chat between a family and one team member or
  between two families.
- The service checks: family participants are active adults among the dojo's families, team
  participants active champions or mentors; `about_ninja` only in a dojo chat, one of that family's
  children; a direct message has 2 to 8 team members; threads, polls and files only in team chats;
  a scheduled message is in the future and sent by `conversations.tasks.send_scheduled` (beat every
  minute, `periodic`); a family is never given a way to post in a group; edits within 15 minutes and deletes within 24
  hours by the author; the limits of decisions 6 and 7.
- **Delivery** is one row per recipient of a team message to families (not for team chats), saying
  how they were told; "couldn't be delivered" is read from the mail's own status, so a bounce found
  later shows.
- **The dojo chat's timeline** is two queries per page (50 items before the cursor): its messages,
  and the family's mails for that dojo in the shown categories (a new index on `EmailMessage (user,
  dojo, created_at)`, the biggest table: time the migration on a copy of production first), merged
  by time.
- **Search** is MySQL full-text on `Message.body` (a `FULLTEXT` index, InnoDB), always filtered to
  the chats `can_read` allows before ranking; at this size that's enough, no search server.
- Unread counts come from `last_message_at > last_read_at`; the nav's badge goes through
  `accounts/navigation.py` (cached per account) and is cleared on commit for the recipients.
- Rows per year (proposal, for `monitoring/capacity.py`): per dojo 80 chats, 2,000 messages,
  2,000 reactions and 10,000 deliveries, mostly from Announcements and session groups.

## Screens

### The chat app (`/chat/`)

A full-height app shell of its own (`conversations/templates/conversations/_chat_shell.html`), not
the account page or the admin area: the site's top nav stays, the rest of the screen is the app.

- **Wide screens (Slack):** three columns. Left, a narrow column of dojo icons with unread dots (the
  spaces), and *All* at the top. Middle, the chat list of the picked space in sections: for a family
  *Dojo* (its dojo chat), *Announcements*, *Groups*; for the team also *Families* (the shared inbox:
  dojo chats that need an answer first, then the rest), *Threads* (followed threads with unread
  replies), *Channels* (`#team`, session teams, the rest) and *Direct messages*. Right, the open chat, with *Chat info* sliding in from the right.
- **Phones (WhatsApp):** the chat list full screen, every space together with the dojo's icon on each
  row, a filter by dojo at the top, and a *New chat* button (team only) at the bottom; a chat opens
  full screen with a back arrow; *Chat info* is its own screen.
- **The chat:** a header (name, the dojo, members count, tap for *Chat info*), the pinned message
  under it, the timeline, and the box at the bottom with emoji, the *About* picker in dojo chats, a
  paperclip in team chats, and *Send*.
- **Bubbles:** your own on the right in the brand colour (`--primary`, `--on-primary`), others on the
  left on `--surface-sunken`; in a family's view the team's messages carry the author's name, in the
  team's view of a dojo chat "your side" is the whole team. Time and ticks at the bubble's corner,
  "edited", reactions under it, the quoted message inside it above the text, a day line between
  days, same-author runs grouped. Mail tiles centred and outlined between the bubbles in a dojo chat.
- **Message actions:** a long-press (touch) or the hover menu (mouse) opens *Reply*, the six
  reactions, *Copy*, *Edit*, *Delete*, *Pin*, *Info* (team, on its own messages), *Report*; a swipe
  right on a phone is *Reply*. Every action is also a button in a menu reachable by keyboard.
- **New chat** (team): *Message a family* (pick a child or a family), *New announcement group*
  (children picked from the Members list or a session's bookings), *New channel* (a title and team
  members), *Direct message* (one to seven team members).
- **Team tools in the box:** *Reply in thread* opens the thread in the right column (wide screens) or
  its own screen (phones); the box's *+* menu offers *Poll*, *Who's available?*, *File* and, on the
  send button's arrow, *Schedule*. *Saved* and *Scheduled* are in the space's menu.
- **Settings** (a gear in the app): mail frequency, notifications on this device (*Turn on
  notifications*, which asks the browser), the devices with push, and a link to Mail preferences.

### How it's built

- Server-rendered like the rest of the site: htmx for sending, loading earlier messages
  (`hx-swap="afterbegin"`), reactions, edits and the info panel; **the chat list and the open chat
  update live** over `conversations.consumers.ChatConsumer` at `/ws/chat/` (one socket per tab, all
  the person's chats; the same `AllowedHostsOriginValidator(AuthMiddlewareStack(...))` and an access
  check per event through `can_read`). The consumer pushes rendered fragments with
  `hx-swap-oob` (a new bubble, a changed bubble, a list row moving to the top, ticks turning blue,
  typing), which `htmx-ext-ws` applies without client-side templates.
- **JavaScript where htmx can't** (in `bundle.js`, `CoderDojo.initChat`): keeping the view scrolled to
  the bottom, long-press and swipe, the typing signal (throttled, sent over the socket), the emoji
  picker, Ctrl/⌘+Enter, and the service worker registration and push permission. No client-side
  framework.
- **Without a connection** the app still works: sending is a POST, a reload shows what's new.
  Without JavaScript too: links instead of menus, forms instead of htmx, `#latest` after sending.
- **Accessibility (WCAG 2.2 AA):** the timeline is a list in `role="log"` (`aria-live="polite"`);
  each bubble says in text who wrote it and when, its ticks as text ("read"), not only by side,
  colour or icon; every gesture has a button; targets at least 24 px; at 320 px wide the list and
  the chat reflow without sideways scrolling; `check_a11y.py` covers the app's pages.
- **The Content-Security-Policy** gains `worker-src 'self'` and `manifest-src 'self'` for the service
  worker and manifest (`/sw.js` served from the site's root so it can control `/chat/`); push needs
  no outside script.

### Elsewhere on the site

- The account page and the account menu show *Chats* with the unread count; the dojo's admin sidebar
  shows *Chats* with the count of families waiting for an answer, both linking to `/chat/` on that
  dojo's space.
- *Message this dojo*, *Message the family*, *Message the session's families* and *Message the
  session's team* (decision 8) open the right chat in the app.
- The organisation's *Reported chats* and *Chat log* pages (decision 13).
- A ninja's own login has no *Chats* link, and `/chat/` gives it a 404.

## Replies by email: how it runs

- **The mailbox:** a replies mailbox at Level27 that takes plus-addressing (`MESSAGES_REPLY_ADDRESS`,
  e.g. `reply+{token}@…`; empty = feature off). In the devcontainer, Mailpit's POP3 like the bounce
  mailbox, and a DEBUG-only `manage.py simulate_reply <mail id> "text"`.
- **The job:** `conversations.tasks.process_replies` (beat every 2 minutes, `periodic`) reads new
  messages with `mailing/bounce.py`'s mailbox classes and `ProcessedImapMessage`, and hands each to
  `services.post_email_reply`; one it can't use is logged with its reason and counted for
  `/metrics/`.
- **The token** is a signed `user:dojo:mail` triple, no expiry (a family can answer a year-old
  reminder), with no personal data in clear.
- **Bounces stay separate:** the envelope sender is still the bounce mailbox.

## Phases

> **Phase 1 is built** (1 December 2026, the `conversations` app). Where an open point was still
> open, it follows the proposal: one chat per account (open point 1), the contact form left as it
> is (2), the message text in the mail (3), the proposed numbers (4), no organisation dojos (5),
> champion and mentors (6). Built differently from the plan: one socket per open page, `/ws/chat/<id>/`
> (`/ws/chat/` for the list alone), wired like the admin side's bell (access checked at connect,
> a hidden never-swapped `<div ws-connect>`), pushing the open chat's bubbles and the list row; the mail delay is a once-a-minute beat job over `Delivery` rows, not a delayed task; the
> audit log records a chat starting and being reported, not an admin removing a message.
> Not yet: long-press and swipe (the ⋯ menu on each message covers them), typing, pins, search (phases 2 and 4),
> `monitoring/capacity.py` rows.
>
> **Phase 2, first part built** (1 December 2026): the team space's chats. `Conversation.kind`
> `team_channel` (`#team` following the whole team, a session's channel following `Event.team`,
> channels the team picks) and `direct` (two to eight team members, not readable by the champion),
> `Participant.left_at`/`is_admin`, kept in step by signals on `DojoMembership` and `Event.team`
> (`conversations/signals.py`), a direct message rings the bell, a channel doesn't, mail through
> `chat_team_messages`, "read by N of M" in channels. `core.privacy_registry` now takes several
> lookups per subject (a message is its family's and its author's).
>
> **Phase 2, second part built**: threads (`Message.thread_root`, `also_to_channel`; a thread is
> its own page, `/chat/<id>/thread/<message id>/`, with its own socket path, rather than a side
> column), mentions (`Mention`; `@` and the team name or first name, `@channel`, the champion's
> only in #team; a mention is mailed even in a muted chat), up to three pins per team chat
> (`Message.pinned_at`), and "… is typing" sent over the chat's socket (never stored, chats of up
> to 20 people).
>
> **Phase 2, third part built**: polls in team chats (`Poll`, `PollOption`, `PollVote`; 2 to 10
> answers, one or several, anonymous or not, closing after a day, three days or a week) and the
> availability poll for a coming session (Yes / Maybe / No, `PollOption.availability`), whose yes
> answers go on the session's team in one click (`services.add_yes_to_team`: active memberships of
> the session's dojo, by someone with `MANAGE_EVENTS`, the session form's own rule).
>
> **Phase 2, fourth part built**: sending later in team chats (`Message.send_at`, up to 60 days;
> hidden from everyone but its author until `services.publish_due`, beat `chat-scheduled` every
> minute, sends it as a normal message; dropped when its author can no longer write there; not yet
> for chats with families, which come with Announcements in phase 3), saved messages and reminders
> (`SavedMessage`; in an hour, tomorrow 9:00 or a week; a bell notification from the same job). A
> fix along the way: in a team chat only your own messages can be deleted.
>
> **Phase 2 built** with its last part: files in team chats (`Attachment`; PDF, JPEG or PNG of at
> most 10 MB through `core.uploads.validate_document_upload`, images rebuilt by `shrink_image`
> without metadata and refused when unreadable, private storage, served by `chat_file` to the
> chat's readers only, deleted with their row; office documents not yet), formatting in team chats
> (`*bold*`, `_italic_`, `` `code` ``), clickable links (every link in team chats; in chats with
> families the site's own pages, other sites through "You're leaving the site", `chat_leaving`) and
> previews of the site's own session and dojo pages (`queries.link_previews`). Not built in phase
> 2: a separate *Threads* view of followed threads, and threads as a side column.
>
> **Phase 3 built** (Announcements and announcement groups; family groups were dropped earlier:
> families never see each other). `Conversation.kind` `announcements` (one per dojo, following its
> families. Taken in: parents and legal guardians of its current children,
> `access.announcement_families`, its home-dojo children and those signed up, place or waiting
> list, for one of its sessions that hasn't ended and isn't cancelled; on every post
> (`sync_members`) and on every chat page with the list (`services.join_family_announcements`).
> Kept: never let go because a session ended or a place was given back; only when no child of the
> family has anything to do with the dojo any more (`access.linked_children`: home dojo, a
> registration or a `RegistrationCancellation`, e.g. a guardian removed from the child). The
> family removes the chat itself (*Remove this chat*, `Participant.opted_out`), and a sign-up
> there after that brings it back (`access.signed_up_since`, on `Registration.created_at`) and
> `announcement_group` (a session's families, `include_waiting` for its waiting list, or families
> of children the team picked, at most 60). The team posts (the team first in `access.side_in`, so a
> champion who's a parent there still posts), families read, react (counts only) and answer with
> *Reply privately*: a message in their own dojo chat with `Message.answers`. Members are kept in
> step when someone opens their chats or the team posts (`services._sync_families`), never adding
> back a family that left a group (`Participant.opted_out`; Announcements only with a new sign-up). Announcements mail as `dojo_news`
> (`chat_announcements`; the news choice and dojo mute apply, no daily summary, at most
> `MESSAGES_ANNOUNCEMENTS_PER_DAY` = 3), groups as `messages` (`chat_group_messages`); in a
> picked group families the dojo hadn't been in touch with for 30 days count towards the daily
> first-contact limit (`Delivery.first_contact`). The team sees under each message "told N of M ·
> read by … · N private answers" and *Info* per family. A family's export holds its deliveries for
> these, not the team's text (it's to many families, not about one).
>
> **Phase 4 built**: search (`queries.search`: a case-insensitive search of the text, the author
> or messages with a file, over only the chats you may read, never a deleted or scheduled message;
> not MySQL full-text as proposed: messages are kept a year, and InnoDB's full-text index only
> sees committed rows), pinned chats (at most three, `Participant.pinned`) and archived ones
> (`Participant.archived`, back on a new message), and *Chat info* for every kind of chat (a dojo
> chat's readers and your settings; a team chat's members and files; a group's families).
>
> **Phase 5, first part built**: the mails in the dojo chat. The booking, waiting-list and
> reminder mails now record their dojo (`mailing.automated._send_to_family(dojo=)`; it only mutes
> `dojo_news`, so who gets them is unchanged; older mails have none and get no tile), an index on
> `EmailMessage (user, dojo, created_at)` (`mailing` 0023: time it on a copy of production before
> deploying), and `queries.mail_tiles` merged into a dojo chat's timeline per page: registration,
> reminder and dojo_news mails that were sent, bounced or failed, never a suppressed one, a test,
> account mail or a `chat_*` mail; a tile shows the kind, subject, time and "Couldn't be delivered",
> never the body.
>
> **Phase 5, second part built**: answering by email. Built differently from the plan: the token
> names the account and where the answer goes (`d` + a dojo: the family's dojo chat, for tile mails
> and a group's announcements; `c` + a chat: a team member answering), not the mail, since the mail
> has no id yet when `send()` picks its Reply-To; the mail answered comes from the reply's
> `In-Reply-To`/`References` instead. It's a 64-bit HMAC (salt `conversations.reply`) over ids in
> base 36, lowercase, so the address stays short and survives a server that changes its case
> (`conversations/reply_tokens.py`). No `mail-parser-reply`: the quote cutting is our own small
> module (`conversations/quotes.py`: `>` lines, "On … wrote:" and its Dutch, French and German
> forms, also over two lines, Outlook's "Original Message" and header blocks, `-- ` signatures,
> "Sent from my iPhone", HTML quote containers), so no new dependency. `mailing` gets the reply
> address through `mailing.reply_addresses` (registered in `ConversationsConfig.ready()`), which
> takes the place of a dojo's own address for registration, reminder and dojo_news mail;
> `mailing/bounce.py`'s readers take a `MailboxConfig`, and the replies mailbox keeps its own
> handled-mail log under the name `replies`. `Message.by_email`, `in_reply_to_mail`,
> `attachments_dropped`. `MESSAGES_REPLY_*` settings; `MESSAGES_REPLY_AUTHSERV_ID` is our mail
> server's name in `Authentication-Results` (only its header counts); the check is off only in the
> devcontainer (Mailpit adds none). Open point 7 follows the proposal (refused when the role asks
> for more than a password). A refused reply is logged with its reason and counted on `/metrics/`
> (`coderdojo_events_total{event="chat_reply"}` by outcome code; pushes as `chat_push`, plus
> `coderdojo_chat_push_devices` and `coderdojo_chat_deliveries_pending`, `conversations/metrics.py`).
> Production still needs the replies mailbox at Level27 and open point 8 confirmed before
> `MESSAGES_REPLY_ADDRESS` is set.
>
> **Phase 6 built**: the app on the phone. `/manifest.webmanifest` and `/sw.js` (`conversations/pwa.py`,
> served from the root, the worker registered for `/chat/`; it only shows pushes and opens the chat,
> no caching), linked from the chat's pages only (`_app_head.html`). `PushSubscription` (one per
> browser, unique on the endpoint's SHA-256 since MySQL can't index the URL whole, at most 10 per
> account, removed on 404/410 or after 10 failures in a row; its address must be on a known push service,
> `settings.WEB_PUSH_SERVICE_HOSTS`, checked when it's added and before every push, and redirects aren't
> followed, so an account can't make the worker post anywhere else) and `Delivery.pushed_at` with a
> `pushed` outcome: the mail job skips a recipient a push reached ("mail as the fallback"), and the
> team sees "Pushed at 10:51". A new message queues `conversations.tasks.push_new_message` on the
> default queue on commit, only when a recipient has a device; a muted chat pushes nothing unless
> it mentions them. Built differently from the plan: `http-ece` and `py-vapid` instead of
> `pywebpush` (which pulls in aiohttp; `conversations/push.py` does the HTTP with `requests`), the
> VAPID key is only the private key (`WEB_PUSH_VAPID_PRIVATE_KEY`, `manage.py vapid_keys`; the
> public key is worked out from it), and the settings page (*Notification settings*, was *Mail
> settings*) has *Send a test notification*. The Content-Security-Policy gains `worker-src 'self'`
> and `manifest-src 'self'`; the Permissions-Policy needs no change (notifications and push aren't
> policy-controlled features).
>
> **Visitor chats built** (3 December 2026, decision 21; replaces PR #65): `conversations/visitors.py`
> (`request_message`, `confirm`, `write_from_visitor`, `block`/`unblock`, `stop_mail`,
> `mail_answers`; `VisitorError`), the pages `chat_visitor_write`, `chat_visitor_confirm`,
> `chat_visitor_stop` and the team's `chat_visitor_block`, the mails `chat_visitor_confirm` and
> `chat_visitor_messages` (service mail through `mailing.services.send_to_address`, which gained
> `reply_to` and `idempotency_key`), `Delivery.user` nullable for the visitor, and the `v` reply
> token in `conversations.replies`. Not built: moving a visitor chat into a family's dojo chat when
> the visitor later makes an account with the same address (open point 12).


1. **Dojo chats.** The app, model, service, access and privacy declarations; `MESSAGE_FAMILIES`; the
   `/chat/` app with the spaces, the chat list, the dojo chat and the team's *Families* inbox, live
   over Channels (`ChatConsumer`, tested with `TransactionTestCase`); ticks and read state; reply,
   react, copy, edit, delete; *Message this dojo* and *Message the family*; mail notifications (the
   `messages` category, frequency, mute, the delayed announcement, the daily summary, `Delivery`
   and what the team sees of it); the bell and *Needs attention*; reporting; retention, export and
   erasure; tests (gating and 404s, a ninja login gets nothing, the limits, edit and delete windows,
   delivery states); `check_a11y.py`; help pages for families and teams in three languages.
2. **Team space.** `#team`, a session's team channel, picked channels, direct messages and group
   DMs, threads, @mentions and `@channel`, typing, pins, files, formatting and link previews, polls
   and the availability poll, scheduled sending, saved messages and reminders; tests that nobody
   outside a channel or a direct message can open it (the champion included), that a family or a
   youth mentor can never be put in a direct message, and that an availability poll changes the
   session's team only through its rules.
3. **Announcements and announcement groups.** Announcements, a session's announcement group, picked
   announcement groups, *Reply privately*. Tests that a family never sees another family (no member
   list, no other family's answer), can't post in a group, and that no group names a child.
4. **Search, pin and archive chats, chat info.**
5. **The mails in the dojo chat, and answering by email.** `dojo` on every mail about a dojo, the
   index, the tiles; then the replies mailbox and `process_replies` (Production needs the mailbox at
   Level27 first). New dependency: `mail-parser-reply` (`requirements.in`, `MAINTENANCE.md`).
6. **The app on the phone.** Manifest, service worker, Web Push (`pywebpush` and VAPID keys in the
   production `.env`), the devices list, "Pushed at" in delivery. New dependency in `requirements.in`
   and `MAINTENANCE.md`; the CSP and `Permissions-Policy` changes, with `SecurityHeadersTests`.

## Open points

1. **Co-guardians.** A dojo chat belongs to one account (the proposal), so separated parents (§27)
   each have their own; picking a child reaches every responsible guardian, each in their own chat.
   Confirm.
2. ~~**The contact form (PR #65)**~~ Settled (3 December 2026): a visitor's message lands in the
   dojo's inbox as a visitor chat, confirmed from the visitor's mailbox first (decision 21).
3. **The message text in notifications** (push and mail): with it (the proposal), people read on the
   lock screen and in their mailbox; without it, only "New message from Dojo Ghent".
4. **The numbers:** 3 Announcements a day, 20 families a day reached first, 60 families in a picked
   group, 15 minutes to edit, 24 hours to delete, 365 days for a message, 10 minutes before a mail,
   18:00 for the summary, typing shown up to 20 people.
5. **Organisation dojos** (CoderDojo Girlz, Coolest Projects): a space of their own, or not in phase 1
   (the proposal)?
6. **Mentors or only the champion** with families? The proposal gives `MESSAGE_FAMILIES` to both.
7. **The team answering by email** when their role requires two-step login: refused (the proposal),
   or allowed since the reply address is secret and the sender is checked.
8. **The authentication check on email replies** needs Level27's mail server to add
   `Authentication-Results`. To confirm before phase 5.
9. **Youth mentors in team chats:** never; only their session's team channel with their guardians
   told; or only with their guardians' consent.
10. **Photos in chats with families.** Parents will ask for the session's photos. The proposal keeps
    them out: a photo of children sent to many families needs every child's photo consent, which the
    site doesn't record. If wanted later, it needs a photo consent per child first.
11. **Read receipts** can't be switched off (the proposal: the team needs to know a family saw a
    message about their child). WhatsApp lets people switch them off; should families be able to?
12. **A visitor who makes an account later.** Their visitor chat stays separate from the family's
    dojo chat they get then. Move its messages into the family's chat when the account's address
    is the visitor chat's (confirmed both times), or leave them apart (the proposal, for now)?
