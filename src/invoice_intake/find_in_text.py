"""Questions about the words of a document: is this value there, whole, and called what we think?

A value needs a label we know. Without one a person looks at it. Blocking the labels that are
wrong is not enough, because there is always another one: a date can also be "printed on".
"""

import re
import unicodedata
from collections.abc import Collection, Iterator

from invoice_intake.bank_lines import BANK
from invoice_intake.values import CURRENCIES_FOR_SYMBOL, DASHES, KNOWN_CURRENCIES, number_key

LONGEST_LABEL = 200
CURRENCY = rf"(?:\b(?:{'|'.join(KNOWN_CURRENCIES)})\b|[{''.join(CURRENCIES_FOR_SYMBOL)}])"

_INVOICE = (
    r"(?:tax |vat |commercial |freight )?(?:invoice|bill|rechnung|inv|credit note|gutschrift)"
)
_LABELS = {
    "number": rf"(?:.*\b(?:our|the|this|attached|is|for|find|see) )?{_INVOICE}"
    r"s?(?: ?(?:no|nr|num|number|nummer|id|ref|reference))?",
    "issued_on": r"date|datum|dated|issued(?: on)?|issue date|date issued"
    r"|(?:tax )?(?:invoice|bill) (?:date|dated)|rechnungs ?datum"
    r"|date of (?:the |this )?(?:invoice|issue|bill)",
    "subtotal": r"sub ?total|(?:summe )?net(?:to)?(?:betrag|summe)?(?: (?:amount|total|sum))?"
    r"|zwischensumme|total (?:net|before tax|before vat|excluding vat|excl vat|ex vat|excl tax)",
    "tax": r"(?:plus |total |zzgl )?(?:vat|tax|sales tax|gst|mwst|ust|umsatzsteuer|mehrwertsteuer)"
    r"(?: amount| total| at)?",
    "total": r"(?:the )?(?:(?:grand|invoice|gross|overall) )*"
    r"(?:total|amount due|amount payable|balance due|gross|gesamt(?:betrag|summe)?"
    r"|rechnungsbetrag|endbetrag|zahlbetrag|brutto(?:betrag)?)"
    r"(?: (?:amount|sum|due|payable|to pay|gross|is"
    r"|(?:incl|inc|including|inkl)(?: (?:vat|tax|mwst|ust))?))*",
}
_LABEL = {field: re.compile(pattern, re.IGNORECASE) for field, pattern in _LABELS.items()}
# "Invoice HL-1 of 3 April 2026", but not "Invoice for trip 7 of 3 April 2026"
_DAY_OF_AN_INVOICE = re.compile(
    rf"\b{_INVOICE}s?(?: ?(?:no|nr|number|nummer))?[ .:#]*[^\s0-9]*[0-9]\S*"
    r" +(?:of|dated|from|vom|on) *\Z",
    re.IGNORECASE,
)
_ONLY_A_DATE = re.compile(r"date|datum|dated|issued(?: on)?", re.IGNORECASE)
_ABOUT_A_BANK = re.compile(rf"\b{BANK}\b", re.IGNORECASE)
_SAME_SIGN = {"zł": "PLN", "kč": "CZK", "kr": "SEK/NOK/DKK", "fr.": "CHF"}
_PERCENT = re.compile(r"[0-9]+(?:[.,][0-9]+)? ?%")
_TOKEN = re.compile(r"(?<!\S)[(#$€£]?([^\W_][\w./\-]*)")


def holds(text: str, item: str) -> bool:
    return bool(re.search(rf"(?<!\w){as_written(item).pattern}(?!\w)", text))


def as_written(words: str) -> re.Pattern[str]:
    """These words, with any space or new line between them. Matches nothing if there are none."""
    return re.compile(r"\s+".join(re.escape(word) for word in words.split()) or r"(?!)")


def is_whole(text: str, start: int, end: int, is_amount: bool) -> bool:
    """False for 234.50 out of 1,234.50, and for 12.00 out of -12.00 or (EUR 12.00)."""
    value, before, after = text[start:end], text[max(0, start - 12) : start], text[end : end + 12]
    if is_amount:
        before = re.sub(rf"{CURRENCY}\s?\Z", "", before)
        after = re.sub(rf"\A\s?{CURRENCY}", "", after)
        if re.search(rf"[({DASHES}]\s?\Z", before):
            return False
        if re.match(rf"\s?[){DASHES}](?!\w)|\s?CR\b", after, re.IGNORECASE):
            return False
        # Some write 1 234.50, so a group of three digits may belong to what is next to it.
        if re.search(r"[0-9] \Z", before) and re.match(r"[0-9]{3}(?![0-9])", value):
            return False
        if re.match(r" [0-9]{3}(?![0-9])", after) and not re.search(r"[.,][0-9]{2}\Z", value):
            return False
    if re.search(r"\w\Z", before) or re.match(r"\w", after):
        return False
    # A mark belongs to the value when something else comes right on the other side of it.
    joins = rf"[.,/+'’{DASHES}]"
    return not (re.search(rf"\w{joins}\Z", before) or re.match(rf"{joins}\w", after))


def is_half_a_number(text: str, end: int) -> bool:
    """True after "2026" in "Invoice 2026 001"."""
    return bool(re.match(r" [0-9]+(?![\w./\-]| [A-Za-z])", text[end : end + 30]))


def is_named(text: str, field: str, start: int) -> bool:
    """Whether the words in front of a value, or else above it, say that it is this field."""
    if field not in _LABEL:
        return True
    line_start = text.rfind("\n", 0, start) + 1
    in_front = text[max(line_start, start - LONGEST_LABEL) : start]
    if field == "issued_on" and _DAY_OF_AN_INVOICE.search(in_front):
        return True
    if label := _label(in_front):
        if field == "issued_on" and _ONLY_A_DATE.fullmatch(label) and _is_split(in_front):
            return False
        return bool(_LABEL[field].fullmatch(label))
    above = _plain(_above(text, start))
    if field == "number" and " " not in above and not _is_alone(text, start):
        return False  # the heading INVOICE above "12 Dock Road"
    return bool(_LABEL[field].fullmatch(above))


def _is_split(in_front: str) -> bool:
    """True for "Delivery   Date", where the gap tears one label in two."""
    columns = [_plain(column) for column in re.split(r"\s{2,}", in_front.strip())]
    return len(columns) > 1 and bool(columns[-2]) and " " not in columns[-2]


def _is_alone(text: str, start: int) -> bool:
    """Whether nothing follows in the same column."""
    return bool(re.match(r"\S+(?:$|\s{2,}|\n)", text[start : start + LONGEST_LABEL]))


def named(text: str, field: str) -> Iterator[str]:
    """Everything in the text with a digit in it and the label of this field."""
    for match in _TOKEN.finditer(text):
        token = match[1].rstrip(".-/")
        if re.search(r"[0-9]", token) and is_named(text, field, match.start(1)):
            yield token


def other_invoice(text: str, known: Collection[str | None]) -> str | None:
    """The number of an invoice in the text that is not one of these."""
    keys = {number_key(number) for number in known if number}
    return next((item for item in named(text, "number") if number_key(item) not in keys), None)


def without_invoice_numbers(text: str, numbers: Collection[str | None]) -> str:
    """Leaves the numbers out where they are called invoice numbers. Anywhere else, one without
    a letter could be a bank account as well."""
    wanted = sorted({number for number in numbers if number and number.strip()}, key=len)[::-1]
    if not wanted:
        return text
    kept, last = [], 0
    any_of_them = "|".join(as_written(number).pattern for number in wanted)
    for match in re.finditer(rf"(?<!\w)(?:{any_of_them})(?!\w)", text):
        line_start = text.rfind("\n", 0, match.start()) + 1
        in_front = text[max(line_start, match.start() - LONGEST_LABEL) : match.start()]
        if is_named(text, "number", match.start()) and not _ABOUT_A_BANK.search(in_front):
            kept.append(text[last : match.start()])
            last = match.end()
    return "".join([*kept, text[last:]])


def currencies_in(text: str) -> Iterator[tuple[str, set[str]]]:
    """Each currency the text names, as it is written, with those it can stand for."""
    for code in KNOWN_CURRENCIES:
        # "try" and "cad" are words too, so small letters count only beside a figure.
        beside = rf"[0-9]\s?{code}(?![a-z])|(?<![a-z]){code}\s?[0-9]"
        if re.search(rf"(?<![A-Za-z]){code}(?![A-Za-z])|(?i:{beside})", text):
            yield code, {code}
    for written, codes in _SAME_SIGN.items():
        if re.search(
            rf"(?i:[0-9]\s?{re.escape(written)}(?!\w)|(?<!\w){re.escape(written)}\s?[0-9])", text
        ):
            yield written, set(codes.split("/"))
    for sign in dict.fromkeys(letter for letter in text if unicodedata.category(letter) == "Sc"):
        yield sign, CURRENCIES_FOR_SYMBOL.get(sign, set())


def line_at(text: str, start: int) -> str:
    end = text.find("\n", start)
    return text[text.rfind("\n", 0, start) + 1 : end if end >= 0 else None]


def _label(in_front: str) -> str:
    """The words since the last value, from the nearest column that has some."""
    words = re.sub(CURRENCY, " ", _PERCENT.sub("   ", in_front))
    words = re.split(r"\S*[0-9]\S*", words)[-1]
    columns = [plain for column in re.split(r"\s{3,}", words) if (plain := _plain(column))]
    return columns[-1] if columns else ""


def _plain(words: str) -> str:
    """Only the letters, with one space between words."""
    return " ".join(re.sub(r"[\W_0-9]+", " ", re.sub(CURRENCY, " ", words)).split())


def _above(text: str, start: int) -> str:
    """The words in the same column one line up, where a table has its headings."""
    line_start = text.rfind("\n", 0, start) + 1
    if line_start == 0:
        return ""
    before = re.sub(rf"{CURRENCY}\s?\Z", "", text[max(line_start, start - 12) : start])
    if before.strip() and not before.endswith("  "):
        return ""  # in the middle of a sentence, so it has no column
    width = re.match(r"\S+", text[start : start + LONGEST_LABEL])
    above = text.rfind("\n", 0, line_start - 1) + 1
    # Only the part of that line around our column, because a line can be very long.
    first = max(0, start - line_start - LONGEST_LABEL)
    near = text[above + first : min(line_start - 1, above + first + 3 * LONGEST_LABEL)]
    left = start - line_start - first
    right = left + (width.end() if width else 1)
    for cell in re.finditer(r"\S+(?: \S+)*", near):
        if cell.start() < right and left < cell.end():
            return cell.group()[:LONGEST_LABEL]
    return ""
