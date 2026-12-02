Campaigns
=========

A campaign sends one mail to everyone in a segment who wants that kind of
mail: the newsletter, news from their dojo, or volunteering news.

Preparing a campaign
--------------------

Under **Campaigns**, choose **New campaign** and fill in:

- **Name**: for you; people don't see it.
- **Kind of mail**: decides who may get it, based on their mail preferences.
- **Segment**: who it's for (see :doc:`segments`).
- **Template**: the text (see :doc:`mail-templates`). Every person gets it in
  their own language.
- **Template variables**: values the template uses, one per line, like
  ``signup_url: https://...``.
- **Send at**: leave empty to send when you launch it, or pick a time.

The campaign's page shows the mail in every language as it will look, and
how many people it will reach, with examples. **Send a test to me** sends it
to your own address first.

Checking who gets it
--------------------

**Next: check who gets it** opens the list of everyone the campaign will
reach, with their email addresses, in pages of 50. **Search the list** finds
someone by name or address.

- **Remove** takes someone off the list. They show under **Taken off the
  list**, where **Put back** undoes it.
- **Add someone** finds any account by name or email address and adds it,
  even when the segment doesn't pick it. A campaign can also go to only the
  people you added, without a segment.

Mail preferences always come first: someone you add who doesn't want this
kind of mail (for example, who never subscribed to the newsletter) shows
under **Added, but won't get it** and is not sent the mail.

Launching
---------

**Launch**, at the bottom of the list of people, checks the campaign and
sends it (or waits until its time). From that moment the list of people is
fixed: changing the segment afterwards doesn't change who this campaign goes
to, and nobody can be added or removed any more. The mail goes out gradually, so a
large campaign can take a while. Someone who unsubscribes in the meantime
doesn't get it any more.

While it's going out, **Cancel campaign** stops the mail that hasn't been
sent yet. Once everything is out, the campaign shows as **Sent**, with its
results: how many were sent, held back (unsubscribed, blocked addresses),
bounced or failed, and how many people unsubscribed since.

Dojos' own mail
---------------

A dojo's champion can also mail the dojo's own families, to one of a few
prepared groups (see :doc:`../dojo-team/mailing-your-families`). Those mails
are in the same list: **Sent by** shows who sent each one, and lets you show
only the organisation's or one dojo's. You can read a dojo's mail as the
families get it, but only its champion edits, tests and sends it. While
it's going out, you can stop it with **Stop sending**.
