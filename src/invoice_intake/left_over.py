"""What a text says that the invoice does not explain.

A model can leave something out, and a value with a label we never heard of would go unnoticed.
So this does not look for known mistakes. It looks at every amount, date, currency and number of
the kind we deal with, and asks whether the invoice accounts for it.
"""

import re
from collections.abc import Collection, Iterator
from datetime import date
from decimal import Decimal

from invoice_intake.find_in_text import CURRENCY, currencies_in, is_named, other_invoice
from invoice_intake.values import BadValue, DateOrder, number_key, parse_written_date

# Looked for in the letters of a line alone, so "C R E D I T - N O T E" is found as well.
_CREDIT_NOTE = re.compile(
    r"credit(?:note|memo|invoice|advice)|gutschrift|refund|storno|rechnungskorrektur"
    r"|korrekturrechnung|erstattung"
)
_NO_INVOICE = re.compile(
    r"proforma|not(?:an?|atax|avat)invoice|keinerechnung|statementofaccount|accountstatement"
    r"|kontoauszug|quotation|angebot|estimate|kostenvoranschlag"
    r"|cancell?ed|draft|entwurf"
)
_REMINDER = re.compile(r"reminder|mahnung|erinnerung")

_UNIT = r"(?:%|percent\b|prozent\b|km\b|kg\b|to?\b|tonnes?\b|miles?\b|m[23]?\b|ldm\b|hrs?\b|h\b)"
# Two digits at the end make it an amount, whatever it is called.
_WITH_CENTS = re.compile(
    rf"(?<![\w.,/])(?:[0-9]{{1,3}}(?:[.,'’][0-9]{{3}})+|[0-9]+)[.,][0-9]{{2}}"
    rf"(?![0-9]|[.,/\-][0-9])(?!\s?{_UNIT})",
    re.IGNORECASE,
)
# One without cents needs a currency or a word for a sum, and nothing behind it.
_WITHOUT_CENTS = re.compile(
    rf"(?:{CURRENCY}|total|sum|summe|betrag|value|charges|payable|due|(?:to|please|zu) pay"
    rf"|zu zahlen)[ \t:.]*(?:{CURRENCY})?\s?"
    rf"([0-9]{{1,3}}(?:[.,'’][0-9]{{3}})+|[0-9]+)(?=\s?(?:{CURRENCY})?\s?(?:$|\s\s))",
    re.IGNORECASE | re.MULTILINE,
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
    written = [(match.group(), True) for match in _WITH_CENTS.finditer(text)]
    written += [(match[1], False) for match in _WITHOUT_CENTS.finditer(text)]
    for amount, has_cents in written:
        digits = Decimal(re.sub(r"\D", "", amount))
        if (digits / 100 if has_cents else digits) not in sizes:
            return amount
    return None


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


def _invoice_dates(text: str, order: DateOrder) -> Iterator[date]:
    for match in _DATE.finditer(text):
        if is_named(text, "issued_on", match.start()):
            try:
                yield parse_written_date(match.group(), order)
            except BadValue:
                continue
