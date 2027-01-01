"""What kind of file came in, and the text of every PDF, email and attachment in it.

One file can hold several parts, because an email can bring several invoices. A part that we
cannot read is still a part, with the problem written out, so that nothing disappears.
"""

import io
import logging
import re
import unicodedata
from dataclasses import dataclass
from email import message_from_bytes, policy
from email.message import EmailMessage, MIMEPart
from html.parser import HTMLParser
from typing import Literal

from pypdf import PdfReader

from invoice_intake.csv_reader import Unreadable

# It writes about every damaged file, which is for the person to hear and not for the terminal.
logging.getLogger("pypdf").setLevel(logging.CRITICAL)

Kind = Literal["csv", "pdf", "email"]

MOST_PAGES = 20
MOST_ATTACHMENTS = 10
LONGEST_TEXT = 30_000  # letters, so that one document cannot cost much to read
WIDE_GAP = "   "
CSV_ENDINGS = (".csv", ".tsv", ".txt")


@dataclass(frozen=True)
class Part:
    kind: Literal["csv", "text"]
    data: bytes = b""  # of a CSV
    lines: tuple[str, ...] = ()  # of anything else
    problem: str | None = None


@dataclass(frozen=True)
class SplitFile:
    parts: tuple[Part, ...]
    # What else the sender wrote: the text of an email whose invoices are attached, or the other
    # version of the same text. It can say "we have a new bank".
    covering: tuple[str, ...] = ()


def kind_of(data: bytes, name: str) -> Kind:
    """A PDF is known by its first letters, because its name can be wrong."""
    ending = name.casefold()
    if data.startswith(b"%PDF-") or ending.endswith(".pdf"):
        return "pdf"
    return "email" if ending.endswith(".eml") else "csv"


def split(data: bytes, kind: Kind) -> SplitFile:
    if kind == "csv":
        return SplitFile((Part("csv", data=data),))
    if kind == "pdf":
        return SplitFile((_pdf(data),))
    return _email(data)


def _pdf(data: bytes) -> Part:
    try:
        pdf = PdfReader(io.BytesIO(data))
        if pdf.is_encrypted:
            return Part("text", problem="The PDF is locked with a password.")
        if len(pdf.pages) > MOST_PAGES:
            return Part("text", problem=f"The PDF has more than {MOST_PAGES} pages.")
        # "layout" keeps the columns of a table apart, as they are on the paper.
        pages = [page.extract_text(extraction_mode="layout") for page in pdf.pages]
        text = "\n".join(_narrower(page) for page in pages)
    except Exception as error:  # a damaged PDF can fail in any way at all
        raise Unreadable("unreadable_file", "The PDF is damaged.") from error
    if not text.strip():
        return Part("text", problem="The PDF has no text in it, so it is probably a scan.")
    return _text(text)


def _narrower(page: str) -> str:
    """Close the wide gaps between columns, by the same amount on every line of the page.

    What stood in one column still does, and a person sees the amounts without scrolling.
    """
    lines = page.splitlines()
    in_columns = [line for line in lines if WIDE_GAP in line.rstrip()]
    kept, gap = [], 0
    for place in range(max(map(len, in_columns), default=0)):
        gap = gap + 1 if all(line[place : place + 1] in ("", " ") for line in in_columns) else 0
        if gap <= len(WIDE_GAP):
            kept.append(place)
    return "\n".join(
        "".join(line[place : place + 1] for place in kept) if WIDE_GAP in line.rstrip() else line
        for line in lines
    )


def _text(text: str) -> Part:
    lines = _lines(text)
    if sum(map(len, lines)) > LONGEST_TEXT:
        return Part("text", problem="The document is too long to be one invoice.")
    return Part("text", lines=lines)


def _lines(text: str) -> tuple[str, ...]:
    """The lines with something on them. Letters that look the same become the same."""
    plain = unicodedata.normalize("NFKC", text.replace("\0", ""))
    return tuple(line.rstrip() for line in plain.splitlines() if line.strip())


def _email(data: bytes) -> SplitFile:
    message = message_from_bytes(data, policy=policy.default)
    assert isinstance(message, EmailMessage)  # that is what this policy makes
    texts: list[str] = []
    others: list[str] = []
    attached: list[MIMEPart] = []
    _collect(message, texts, others, attached)

    written, other = "\n".join(texts), "\n".join(others)
    if len(attached) > MOST_ATTACHMENTS:
        problem = f"The email has {len(attached)} files attached, which is too many at once."
        return SplitFile((Part("text", problem=problem),))
    if attached:
        parts = tuple(_attachment(item) for item in attached)
        return SplitFile(parts, _lines(f"{written}\n{other}"))
    if not written.strip():
        raise Unreadable("empty_file", "The email has nothing in it.")
    return SplitFile((_text(written),), _lines(other))


def _collect(
    message: EmailMessage, texts: list[str], others: list[str], attached: list[MIMEPart]
) -> None:
    """Sort an email into what it says and what is attached, forwarded emails included.

    Many emails say the same thing twice, as plain text and as a page. We read the plain one,
    but a person sees the page, so what it says is kept too.
    """
    plain, page = message.get_body(("plain",)), message.get_body(("html",))
    versions = [_written(body, attached) for body in (plain, page) if body is not None]
    texts += versions[:1]
    others += versions[1:]

    for item in message.iter_attachments() if message.is_multipart() else ():
        if item.get_content_type() == "message/rfc822":
            inner = item.get_content()
            if isinstance(inner, EmailMessage):
                _collect(inner, texts, others, attached)
        elif item.get_content_maintype() == "image" and item.get("Content-ID"):
            continue  # part of the look of the email, such as a logo
        else:
            attached.append(item)


def _written(body: MIMEPart, attached: list[MIMEPart]) -> str:
    try:
        content = str(body.get_content())
    except (LookupError, ValueError):  # letters saved in a way nobody knows
        attached.append(body)
        return ""
    return _without_tags(content) if body.get_content_subtype() == "html" else content


def _attachment(item: MIMEPart) -> Part:
    name = item.get_filename() or "without a name"
    data = item.get_payload(decode=True)
    if not isinstance(data, bytes):
        return Part("text", problem=f'The attached file "{name}" cannot be opened.')
    kind = kind_of(data, name)
    if kind == "pdf":
        try:
            return _pdf(data)
        except Unreadable:
            return Part("text", problem=f'The attached file "{name}" is damaged.')
    if kind == "csv" and name.casefold().endswith(CSV_ENDINGS):
        return Part("csv", data=data)
    return Part("text", problem=f'The attached file "{name}" is not a PDF or a CSV.')


class _Words(HTMLParser):
    """The text of a web page, with a new line where a person would see one."""

    BREAKS = {"p", "div", "br", "tr", "li", "table", "h1", "h2", "h3"}
    HIDDEN = {"style", "script", "title"}

    def __init__(self) -> None:
        super().__init__()
        self.text: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.HIDDEN:
            self.hidden += 1
        elif tag in self.BREAKS:
            self.text.append("\n")
        elif tag in ("td", "th"):
            self.text.append("  ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.BREAKS:
            self.text.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.text.append(re.sub(r"\s+", " ", data))


def _without_tags(html: str) -> str:
    words = _Words()
    words.feed(html)
    words.close()
    return "".join(words.text)
