"""What a text says that the invoice does not explain.

A model can leave something out, and a value with a label we never heard of would go unnoticed.
So this does not look for known mistakes. It looks at amounts, currencies, numbers like ours and
dates that could be the invoice's, and asks whether the invoice accounts for them.

What it lets pass: a figure with a unit such as km or days, a whole number with neither a currency
nor a word for a sum beside it, and a date that is called something else, such as a due date.
"""

import re
from collections.abc import Collection, Iterator
from datetime import date
from decimal import Decimal

from invoice_intake.find_in_text import CURRENCY, currencies_in, is_named, other_invoice
from invoice_intake.values import (
    KNOWN_CURRENCIES,
    MONTH,
    BadValue,
    DateOrder,
    number_key,
    parse_written_date,
)

# Looked for in the letters of a line alone, so "C R E D I T - N O T E" is found as well.
_CREDIT_NOTE = re.compile(
    r"(?<!ac)credit(?!terms|limit|card|insurance|days|period|check|control|or|application)"
    r"|kreditnot|gutschrift|refund|overpayment|storno|rechnungskorrektur|korrekturrechnung"
    r"|erstattung|überzahlung"
)
_NO_INVOICE = re.compile(
    r"proforma|not(?:an?|atax|avat)invoice|keinerechnung|statementofaccount|accountstatement"
    r"|kontoauszug|quotation|angebot|estimate|kostenvoranschlag"
    r"|cancell?ed|draft|entwurf"
)
_REMINDER = re.compile(r"reminder|mahnung|erinnerung")

# What can stand behind a figure that is no amount: 120.50 km, 20%, 30 days, 4 pallets.
_COUNTED = re.compile(
    r"\s?(?:%|(?:percent|prozent|km|kg|t|tonnes?|miles?|m[23]?|ldm|hrs?|h|days?|tage?n?|weeks?"
    r"|pallets?|paletten|loads?|items?|positionen|pieces|pcs|stk|boxes|lines?|shipments?)\b)",
    re.IGNORECASE,
)
# 1,150.00 and 1 150.00 and 150 and 150.0 and 150,- and also EUR150 without a space.
_FIGURE = re.compile(
    rf"(?:(?<![\w.,/])|(?<=(?<![A-Z])(?:{'|'.join(KNOWN_CURRENCIES)})))"
    r"([0-9]{1,3}(?:[ .,'’][0-9]{3})+|[0-9]+)(?:[.,]([0-9]{1,2}|[\-–—]{1,2}))?"  # noqa: RUF001
    r"(?![0-9]|[.,/\-][0-9])",
    re.IGNORECASE,
)
_CURRENCY_IN_FRONT = re.compile(rf"(?:{CURRENCY})[ \t]{{0,3}}\Z", re.IGNORECASE)
_CURRENCY_BEHIND = re.compile(rf"[ \t]?(?:{CURRENCY})", re.IGNORECASE)
_MONTH_BEHIND = re.compile(rf"(?:st|nd|rd|th|\.)? {MONTH}", re.IGNORECASE)
_SUM_IN_FRONT = re.compile(
    r"(?:total|sum|summe|betrag|value|charges|payable|due|(?:to|please|zu) pay|zu zahlen)"
    r"[ \t:.]*\Z",
    re.IGNORECASE,
)
_DATE = re.compile(
    r"(?<![\w./-])(?:[0-9]{1,4}[./-][0-9]{1,2}[./-][0-9]{1,4}"
    r"|[0-9]{1,2}(?:st|nd|rd|th|\.)? [^\W\d_]{3,9}\.?,? [0-9]{4}"
    r"|[^\W\d_]{3,9}\.? [0-9]{1,2}(?:st|nd|rd|th)?,? [0-9]{4})(?![\w/-])"
)


def credit_note_in(text: str) -> bool:
    return _search(_CREDIT_NOTE, text) is not None


def no_invoice_in(text: str) -> str | None:
    """A word such as "draft", which says that nothing should be paid on this."""
    return _search(_NO_INVOICE, text)


def reminder_in(text: str) -> str | None:
    """Only for the document itself. An email can remind us of the real invoice attached to it."""
    return _search(_REMINDER, text)


def _search(words: re.Pattern[str], text: str) -> str | None:
    for line in text.casefold().split("\n"):
        if found := words.search(re.sub(r"[\W\d_]+", "", line)):
            return found.group()
    return None


def other_amount(text: str, known: Collection[Decimal]) -> str | None:
    """An amount that is none of these. Signs do not count, and zero never matters."""
    sizes = {abs(amount) for amount in known} | {Decimal(0)}
    return next((written for written, size in _amounts(text) if size not in sizes), None)


def _amounts(text: str) -> Iterator[tuple[str, Decimal]]:
    """Every figure with two decimals, and any other beside a currency or a word for a sum."""
    for match in _FIGURE.finditer(text):
        in_front = text[max(0, match.start() - 20) : match.start()]
        behind = text[match.end() : match.end() + 15]
        has_currency = _CURRENCY_IN_FRONT.search(in_front) or _CURRENCY_BEHIND.match(behind)
        if not has_currency:
            if _COUNTED.match(behind) or _MONTH_BEHIND.match(behind):
                continue
            has_cents = re.fullmatch("[0-9]{2}", match[2] or "")
            if not has_cents and not _SUM_IN_FRONT.search(in_front):
                continue
        whole, cents = re.sub(r"\D", "", match[1]), re.sub(r"\D", "", match[2] or "")
        yield match.group(), Decimal(f"{whole}.{cents or 0}")


def other_number(text: str, known: Collection[str]) -> str | None:
    """A number that looks like one of these but is not, such as A10 when we have A1."""
    keys = {number_key(item) for item in known}
    for shape in {_shape(item) for item in known if re.search(r"[0-9]", item)}:
        for found in re.finditer(rf"(?<![\w-]){shape}(?![\w-])", text, re.IGNORECASE):
            if number_key(found.group()) not in keys:
                return found.group()
    return None


def other_number_or_invoice(
    text: str, invoices: Collection[str], shipments: Collection[str]
) -> str | None:
    """In an email, where a number of digits alone can be anything, such as a phone number."""
    ours = [item for item in (*invoices, *shipments) if re.search(r"[A-Za-z]", item)]
    return other_invoice(text, set(invoices)) or other_number(text, ours)


def _shape(item: str) -> str:
    """NF-20004 becomes a pattern for NF- and any digits. Without a letter to go by, it is only
    for as many digits."""
    digits = "[0-9]+" if re.search(r"[A-Za-z]", item) else None
    return re.sub(r"[0-9]+", lambda run: digits or f"[0-9]{{{len(run[0])}}}", re.escape(item))


def other_currency(text: str, currency: str) -> str | None:
    return next((name for name, codes in currencies_in(text) if currency not in codes), None)


def other_invoice_date(text: str, issued_on: date, order: DateOrder) -> date | None:
    """A date that could just as well be the one of the invoice."""
    return next((day for day in _invoice_dates(text, order) if day != issued_on), None)


def writes_dates_otherwise(text: str, order: DateOrder) -> bool:
    """True if the text has a day such as 06/30/2026, which this order cannot explain."""
    others: list[DateOrder] = ["dmy", "mdy"]
    return any(
        not _is_date(match.group(), order)
        and any(_is_date(match.group(), other) for other in others)
        for match in _DATE.finditer(text)
    )


def _is_date(text: str, order: DateOrder) -> bool:
    try:
        parse_written_date(text, order)
    except BadValue:
        return False
    return True


def _invoice_dates(text: str, order: DateOrder) -> Iterator[date]:
    for match in _DATE.finditer(text):
        if is_named(text, "issued_on", match.start()):
            try:
                yield parse_written_date(match.group(), order)
            except BadValue:
                continue
