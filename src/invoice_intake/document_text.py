"""What kind of file came in, and the text of every PDF, email and attachment in it.

One file can hold several parts, because an email can bring several invoices. A part that we
cannot read is still a part, with the problem written out, so that nothing disappears.
"""

import io
import logging
import re
import unicodedata
from dataclasses import dataclass, field, replace
from email import message_from_bytes, policy
from email.message import Message, MIMEPart
from html.parser import HTMLParser
from typing import Literal, cast

from pypdf import PageObject, PdfReader
from pypdf.generic import ArrayObject, DictionaryObject

from invoice_intake.csv_reader import Unreadable
from invoice_intake.values import without_hidden_letters

# It writes about every damaged file, which is for the person to hear and not for the terminal.
logging.getLogger("pypdf").setLevel(logging.CRITICAL)

Kind = Literal["csv", "pdf", "email"]

MOST_PAGES = 20
MOST_ATTACHMENTS = 10
LONGEST_TEXT = 30_000  # letters, so that one document cannot cost much to read
LONGEST_COVERING = 60_000  # letters around the invoices, which nobody is asked about
LARGEST_LOGO = 0.04  # of the page
LARGEST_LOGO_BYTES = 10_000  # in an email, where we do not see how large it is shown
LITTLE_TEXT = 40  # letters, such as "Page 2 of 2" and the name of a company
WIDE_GAP = "   "
PLAIN = ("7bit", "8bit", "binary")  # an email inside another one may not be packed
CSV_ENDINGS = (".csv", ".tsv", ".txt")


@dataclass(frozen=True)
class Part:
    kind: Literal["csv", "text"]
    data: bytes = b""  # of a CSV
    lines: tuple[str, ...] = ()  # of a CSV too if it was attached, for a letter saved as text
    problem: str | None = None
    notes: tuple[str, ...] = ()  # what we could not read of it, though we read the rest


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
    try:
        return _email(data)
    except Unreadable:
        raise
    except Exception:  # anyone can send us an email, built in any way at all
        problem = "The email is built in a way that we cannot open."
        return SplitFile((Part("text", problem=problem),))


def _pdf(data: bytes) -> Part:
    try:
        pdf = PdfReader(io.BytesIO(data))
        # Many are locked only against changes, and open without a password.
        if pdf.is_encrypted and not _opens(pdf):
            return Part("text", problem="The PDF is locked with a password.")
        if len(pdf.pages) > MOST_PAGES:
            return Part("text", problem=f"The PDF has more than {MOST_PAGES} pages.")
        # "layout" keeps the columns of a table apart, as they are on the paper.
        pages = [_narrower(page.extract_text(extraction_mode="layout")) for page in pdf.pages]
    except Exception as error:  # a damaged PDF can fail in any way at all
        raise Unreadable("unreadable_file", "The PDF is damaged.") from error
    if not any(text.strip() for text in pages):
        return Part("text", problem="The PDF has no text in it, so it is probably a scan.")
    added, notes = _filled_in(pdf)
    for number, (page, text) in enumerate(zip(pdf.pages, pages, strict=True), start=1):
        if _shows_more(page, text):
            notes.append(f"Page {number} has a picture or a drawing that we could not read.")
    return replace(_text("\n".join([*pages, *added])), notes=tuple(notes))


def _opens(pdf: PdfReader) -> bool:
    try:
        return bool(pdf.decrypt(""))
    except Exception:  # a lock that the library does not know
        return False


def _filled_in(pdf: PdfReader) -> tuple[list[str], list[str]]:
    """What somebody typed into a form or a comment, and notes about what we could not open.

    None of it is part of the text of a page. A good invoice is not lost if this goes wrong.
    """
    typed: list[str] = []
    notes: list[str] = []
    try:
        for form_field in (pdf.get_fields() or {}).values():
            if form_field.get("/FT") in ("/Tx", "/Ch"):  # text and choices, no signatures
                typed.append(str(form_field.get("/V") or ""))
        for page in pdf.pages:
            comments = page.get("/Annots")
            for item in comments if isinstance(comments, ArrayObject) else ():
                comment = item.get_object()
                if isinstance(comment, DictionaryObject):
                    typed.append(str(comment.get("/Contents") or ""))
        if pdf.attachments:
            notes.append("The PDF has another file inside it, which we did not open.")
    except Exception:  # a damaged form can fail in any way at all
        notes.append("The PDF has a form or comments that we could not read.")
    return [text for text in typed if text.strip()], notes


def _shows_more(page: PageObject, text: str) -> bool:
    """Whether a person sees more than the text: a picture larger than a logo, or a drawing on
    a page that says nothing else."""
    covered: list[float] = []
    drawn: list[bytes] = []

    def look(operator: bytes, _: object, at: list[float], __: object) -> None:
        if operator in (b"Do", b"INLINE IMAGE", b"BI", b"EI"):
            covered.append(abs(at[0] * at[3] - at[1] * at[2]))  # a picture is 1 x 1
        elif operator in (b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
            drawn.append(operator)

    try:
        page.extract_text(visitor_operand_before=look)
        size = float(page.mediabox.width) * float(page.mediabox.height)
    except Exception:  # it cannot be looked at, so a person does
        return True
    if len(re.sub(r"\W", "", text)) < LITTLE_TEXT:
        return bool(covered or drawn)
    return sum(covered) > LARGEST_LOGO * size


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
    # The small number of a footnote would otherwise become a part of what it stands at.
    apart = re.sub(r"[\u00b2\u00b3\u00b9\u2070-\u209c]", r" \g<0>", text)
    plain = without_hidden_letters(unicodedata.normalize("NFKC", apart))
    return tuple(line.rstrip() for line in plain.splitlines() if line.strip())


@dataclass
class _Mail:
    """An email sorted into what it says and what is attached."""

    texts: list[str] = field(default_factory=list)
    others: list[str] = field(default_factory=list)  # other versions of the same text
    subjects: list[str] = field(default_factory=list)
    attached: list[Message] = field(default_factory=list)
    pictures: list[Message] = field(default_factory=list)  # in the text, or so they say
    pages: str = ""  # the web pages as they came, to see which pictures they show


def _email(data: bytes) -> SplitFile:
    mail = _Mail()
    _sort(message_from_bytes(data, policy=policy.default), mail)
    for picture in mail.pictures:
        name = str(picture.get("Content-ID", "")).strip("<> ")
        is_shown = name and f"cid:{name}" in mail.pages
        if not is_shown or len(picture.get_payload(decode=True) or b"") > LARGEST_LOGO_BYTES:
            mail.attached.append(picture)

    written = "\n".join(mail.texts)
    if len(mail.attached) > MOST_ATTACHMENTS:
        problem = f"The email has {len(mail.attached)} files attached, which is too many at once."
        return SplitFile((Part("text", problem=problem),))
    if mail.attached:
        parts = tuple(_attachment(item) for item in mail.attached)
        return SplitFile(parts, _covering([*mail.subjects, *mail.texts, *mail.others]))
    if not written.strip():
        if mail.pictures:
            return SplitFile((Part("text", problem="The email is only a picture."),))
        raise Unreadable("empty_file", "The email has nothing in it.")
    return SplitFile((_text(written),), _covering([*mail.subjects, *mail.others]))


def _covering(texts: list[str]) -> tuple[str, ...]:
    lines = _lines("\n".join(texts))
    if sum(map(len, lines)) > LONGEST_COVERING:
        raise Unreadable("not_read", "The email is too long for us to check.")
    return lines


def _sort(part: Message, mail: _Mail, is_other_version: bool = False) -> None:
    """Every piece of an email ends up somewhere, whatever it is packed in."""
    if part.get("Subject"):
        mail.subjects.append(str(part["Subject"]))
    kind = part.get_content_type()
    if kind == "message/rfc822" and part.get("Content-Transfer-Encoding", "7bit") not in PLAIN:
        mail.attached.append(part)  # packed in a way that is not allowed, so a person opens it
    elif part.is_multipart():
        # Many emails say the same thing twice, as plain text and as a page. We read the first
        # one that says something. A person may see the other, so what it says is kept too.
        has_versions = kind == "multipart/alternative"
        for inner in cast(list[Message], part.get_payload()):
            before = len(mail.texts)
            _sort(inner, mail, is_other_version)
            is_other_version |= has_versions and len(mail.texts) > before
    elif part.get_content_disposition() == "attachment" or part.get_filename():
        is_shown = part.get_content_maintype() == "image" and part.get("Content-ID")
        in_text = is_shown and part.get_content_disposition() != "attachment"
        (mail.pictures if in_text else mail.attached).append(part)
    elif kind in ("text/plain", "text/html"):
        content = _written(part, mail)
        if content.strip():
            (mail.others if is_other_version else mail.texts).append(content)
    elif part.get_content_maintype() == "image" and part.get("Content-ID"):
        mail.pictures.append(part)
    else:
        mail.attached.append(part)


def _written(body: Message, mail: _Mail) -> str:
    try:
        content = str(cast(MIMEPart, body).get_content())
    except (LookupError, ValueError):  # letters saved in a way nobody knows
        mail.attached.append(body)
        return ""
    if body.get_content_subtype() != "html":
        return content
    mail.pages += content
    return _without_tags(content)


def _attachment(item: Message) -> Part:
    name = without_hidden_letters(item.get_filename() or "without a name")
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
        return Part("csv", data=data, lines=_lines(decoded(data)))
    return Part("text", problem=f'The attached file "{name}" is not a PDF or a CSV.')


def decoded(data: bytes) -> str:
    """Any text, without being sure of its letters. It is only searched, never loaded."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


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
        elif tag in ("sup", "sub"):
            self.text.append(" ")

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
