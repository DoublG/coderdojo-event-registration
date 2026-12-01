"""Building replies by email for the tests and `simulate_reply`."""

from email.message import EmailMessage as Mail
from email.utils import formatdate, make_msgid


def reply_mail(
    sender: str,
    to: str,
    text: str,
    *,
    subject: str = "Re: your dojo",
    in_reply_to: str = "",
    quote: str = "",
    authentication: str = "",
    attachments: int = 0,
    html: str = "",
    headers: dict[str, str] | None = None,
) -> Mail:
    """A reply as a mail program would send it: `text` on top, then `quote`."""
    mail = Mail()
    mail["From"] = sender
    mail["To"] = to
    mail["Subject"] = subject
    mail["Date"] = formatdate(localtime=True)
    mail["Message-ID"] = make_msgid(domain="mail.example.net")
    if in_reply_to:
        mail["In-Reply-To"] = in_reply_to
        mail["References"] = in_reply_to
    if authentication:
        mail["Authentication-Results"] = authentication
    for name, value in (headers or {}).items():
        mail[name] = value
    body = text + (f"\n\n{quote}" if quote else "")
    mail.set_content(body)
    if html:
        mail.add_alternative(html, subtype="html")
    for number in range(attachments):
        mail.add_attachment(b"%PDF-1.4 test", maintype="application", subtype="pdf", filename=f"file{number}.pdf")
    return mail
