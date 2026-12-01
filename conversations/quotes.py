"""Only the new text of a reply by email (DATA_MODEL_MESSAGES.md §32,
decision 17): the quoted mail and the signature cut off. Mail programs mark
a quote in a handful of ways; this module knows the common ones in the
site's three languages, and stops at the first line that starts one:

- a line starting with ">" (the classic quote);
- "On <date>, <name> wrote:", "Op … schreef …:", "Le … a écrit :" (also
  when the program wrapped it onto two lines), "Am … schrieb …:";
- "-----Original Message-----" and its Dutch and French versions, or an
  underscore rule (Outlook);
- a block of "From:"/"Van:"/"De :" followed by "Sent:"/"Date:"/"To:"/…
  (Outlook without the rule);
- "-- " alone, the signature separator, and "Sent from my iPhone"-style
  lines at the very end.

A mail with only HTML is cut at its first blockquote or Gmail/Outlook quote
container, then its tags are removed. Nothing here is perfect: what isn't
recognised stays in the message, never the other way round."""

import html
import re
from email.message import EmailMessage as Mail
from html.parser import HTMLParser

_ATTRIBUTION = re.compile(
    r"^\s*(on\b.+\bwrote|op\b.+\bschreef|le\b.+\ba\s+écrit|am\b.+\bschrieb)\b.*:\s*$",
    re.IGNORECASE,
)
_ATTRIBUTION_START = re.compile(r"^\s*(on|op|le|am)\s+\S", re.IGNORECASE)
_ATTRIBUTION_END = re.compile(r"(wrote|schreef|a\s+écrit|schrieb)\b.*:\s*$", re.IGNORECASE)
_ORIGINAL = re.compile(
    r"^\s*-{2,}\s*(original message|oorspronkelijk bericht|message d'origine|forwarded message|"
    r"doorgestuurd bericht|message transféré)\s*-{2,}\s*$",
    re.IGNORECASE,
)
_RULE = re.compile(r"^\s*_{20,}\s*$")
_HEADER = re.compile(r"^\s*\*?(from|van|de|von)\s*:\*?\s*\S", re.IGNORECASE)
_NEXT_HEADER = re.compile(
    r"^\s*\*?(sent|date|to|subject|verzonden|datum|aan|onderwerp|envoyé|à|objet|gesendet|an|betreff)\s*:",
    re.IGNORECASE,
)
_SENT_FROM = re.compile(
    r"^\s*(sent from my|get outlook for|verzonden vanaf mijn|verstuurd vanaf mijn|envoyé de mon)\b", re.IGNORECASE
)


def new_text(text: str) -> str:
    """`text` (a reply's plain text) up to where the quote or signature starts."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kept: list[str] = []
    for index, line in enumerate(lines):
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if _starts_quote(line, following):
            break
        kept.append(line)
    while kept and (not kept[-1].strip() or _SENT_FROM.match(kept[-1])):
        kept.pop()
    return "\n".join(kept).strip()


def _starts_quote(line: str, following: str) -> bool:
    if line.startswith(">") or line == "-- " or line.strip() == "--":
        return True
    if _ATTRIBUTION.match(line) or _ORIGINAL.match(line) or _RULE.match(line):
        return True
    if _ATTRIBUTION_START.match(line) and not line.rstrip().endswith(".") and _ATTRIBUTION_END.search(following):
        return True
    return bool(_HEADER.match(line) and _NEXT_HEADER.match(following))


class _HtmlText(HTMLParser):
    """The text of an HTML reply up to its first quote container."""

    QUOTE_CLASSES = ("gmail_quote", "moz-cite-prefix", "yahoo_quoted", "protonmail_quote")
    QUOTE_IDS = ("divrplyfwdmsg", "appendonsend", "mail-editor-reference-message-container")
    BREAKS = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.stopped = False
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.stopped:
            return
        values = {name: (value or "").lower() for name, value in attrs}
        if (
            tag == "blockquote"
            or any(name in values.get("class", "") for name in self.QUOTE_CLASSES)
            or values.get("id", "") in self.QUOTE_IDS
        ):
            self.stopped = True
            return
        if tag in ("style", "script", "head", "title"):
            self.skip += 1
        if tag in self.BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("style", "script", "head", "title") and self.skip:
            self.skip -= 1
        elif tag in self.BREAKS and not self.stopped:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.stopped and not self.skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _HtmlText()
    parser.feed(markup)
    parser.close()
    text = html.unescape("".join(parser.parts)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def reply_text(message: Mail) -> str:
    """The new text of a reply: its text/plain part when it has one, else its
    HTML, with the quote and the signature cut off."""
    plain = message.get_body(preferencelist=("plain",))
    if plain is not None:
        return new_text(plain.get_content())
    rich = message.get_body(preferencelist=("html",))
    if rich is not None:
        return new_text(html_to_text(rich.get_content()))
    return ""


def attachment_count(message: Mail) -> int:
    """Files attached to the reply (not inline images, such as a logo in a
    signature)."""
    return sum(1 for part in message.walk() if part.get_content_disposition() == "attachment")
