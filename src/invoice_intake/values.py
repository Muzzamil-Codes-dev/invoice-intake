"""Text to exact amounts, dates and numbers. Anything that could be misread is refused.

Messages carry on from the name of the field, as in "The total" + "is not an amount...".
They never repeat the cell, because a wrong column could hold bank details.
"""

import re
import unicodedata
from datetime import date
from decimal import Decimal
from typing import Literal

DecimalMark = Literal[".", ","]
DateOrder = Literal["dmy", "mdy", "ymd"] | None

# numeric(14,2) in Postgres holds twelve digits before the decimal point.
LARGEST_AMOUNT = Decimal("999999999999.99")
EARLIEST_YEAR = 2000  # anything older is a typing mistake, such as 0026 for 2026
LONGEST_NUMBER = 100

CURRENCIES_FOR_SYMBOL = {
    "€": {"EUR"},
    "£": {"GBP"},
    "$": {"USD", "CAD", "AUD", "NZD", "SGD", "HKD", "MXN"},
}


KNOWN_CURRENCIES = (
    *("EUR", "GBP", "USD", "CHF", "CAD", "AUD", "NZD", "SGD", "HKD", "MXN", "PLN", "CZK", "HUF"),
    *("SEK", "NOK", "DKK", "RON", "BGN", "TRY", "JPY", "CNY", "INR", "AED", "ZAR"),
)

DASHES = r"\-\u2010-\u2015\u2212"  # for inside the brackets of a pattern


def without_hidden_letters(text: str) -> str:
    """Without letters that nobody sees. They can hide a number, and Postgres refuses some."""
    return "".join(
        letter for letter in text if letter in "\n\t\r" or unicodedata.category(letter)[0] != "C"
    )


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_GERMAN = {"mär": "mar", "mai": "may", "okt": "oct", "dez": "dec"}
_MONTH = (
    r"(jan(?:uary|uar)?|feb(?:ruary|ruar)?|mar(?:ch)?|märz|apr(?:il)?|may|mai|june?|juni|july?|juli"
    r"|aug(?:ust)?|sept?(?:ember)?|o[ck]t(?:ober)?|nov(?:ember)?|de[cz](?:ember)?)\.?"
)
_DAY_MONTH_YEAR = re.compile(rf"([0-9]{{1,2}})(?:st|nd|rd|th|\.)? {_MONTH},? ([0-9]{{4}})", re.I)
_MONTH_DAY_YEAR = re.compile(rf"{_MONTH} ([0-9]{{1,2}})(?:st|nd|rd|th)?,? ([0-9]{{4}})", re.I)


class BadValue(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def parse_money(text: str, decimal_mark: DecimalMark) -> Decimal:
    refused = BadValue("bad_value", "is not an amount we can read safely.")
    cleaned = text.strip()

    # Accountants write minus twelve as -12, 12- or (12). Two of these at once is unclear.
    minus_signs = 0
    if cleaned.startswith("(") and cleaned.endswith(")"):
        minus_signs += 1
        cleaned = cleaned[1:-1].strip()
    if cleaned.startswith("-"):
        minus_signs += 1
        cleaned = cleaned[1:].strip()
    if cleaned.endswith("-"):
        minus_signs += 1
        cleaned = cleaned[:-1].strip()
    if minus_signs > 1:
        raise refused

    if cleaned[:1] in CURRENCIES_FOR_SYMBOL:
        cleaned = cleaned[1:].strip()
    elif cleaned[-1:] in CURRENCIES_FOR_SYMBOL:
        cleaned = cleaned[:-1].strip()

    thousands_mark = "," if decimal_mark == "." else "."
    whole = rf"(?:[0-9]{{1,3}}(?:{re.escape(thousands_mark)}[0-9]{{3}})+|[0-9]+)"
    if not re.fullmatch(rf"{whole}(?:{re.escape(decimal_mark)}[0-9]{{1,2}})?", cleaned):
        raise refused

    amount = Decimal(cleaned.replace(thousands_mark, "").replace(decimal_mark, "."))
    if amount > LARGEST_AMOUNT:
        raise BadValue("bad_value", "is too large to be an invoice amount.")
    return -amount if minus_signs else amount


def symbol_disagrees(text: str, currency: str) -> bool:
    """True for "$12.00" on an invoice that says EUR."""
    return any(
        symbol in text and currency not in currencies
        for symbol, currencies in CURRENCIES_FOR_SYMBOL.items()
    )


def parse_date(text: str, order: DateOrder) -> date:
    cleaned = text.strip()
    refused = BadValue("bad_value", "is not a date we can read.")

    # A four-digit year at the front can only mean year, month, day.
    year_first = re.fullmatch(r"([0-9]{4})([-/.])([0-9]{1,2})\2([0-9]{1,2})", cleaned)
    if year_first:
        found = _real_date(int(year_first[1]), int(year_first[3]), int(year_first[4]))
        if found is None:
            raise refused
        return found

    year_last = re.fullmatch(r"([0-9]{1,2})([-/.])([0-9]{1,2})\2([0-9]{4})", cleaned)
    if not year_last or order == "ymd":
        raise refused
    first, second, year = int(year_last[1]), int(year_last[3]), int(year_last[4])
    day_first = _real_date(year, second, first)
    month_first = _real_date(year, first, second)

    if order == "dmy":
        month_first = None
    elif order == "mdy":
        day_first = None

    if day_first and month_first and day_first != month_first:
        raise BadValue(
            "ambiguous_date",
            f"could be {day_first:%-d %B} or {month_first:%-d %B}. "
            "We do not know which way round this carrier writes dates.",
        )
    result = day_first or month_first
    if result is None:
        raise refused
    return result


def parse_written_date(text: str, order: DateOrder) -> date:
    """Also "3 April 2026" and "April 3, 2026", which can only mean one day."""
    if found := _DAY_MONTH_YEAR.fullmatch(text):
        day, month, year = found[1], found[2], found[3]
    elif found := _MONTH_DAY_YEAR.fullmatch(text):
        day, month, year = found[2], found[1], found[3]
    else:
        return parse_date(text, order)
    short = month[:3].lower()
    number = _MONTHS.index(_GERMAN.get(short, short)) + 1
    return parse_date(f"{year}-{number:02d}-{int(day):02d}", "ymd")


def _real_date(year: int, month: int, day: int) -> date | None:
    if year < EARLIEST_YEAR:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def number_key(number: str) -> str:
    """The form used to compare invoice numbers. Leading zeros count."""
    # Every kind of dash and space counts as the plain one, because they look the same.
    letters = unicodedata.normalize("NFKC", number)
    return "".join(
        letter
        for letter in letters
        if not (letter.isspace() or letter in "./\u2212" or unicodedata.category(letter) == "Pd")
    ).upper()


def parse_number(text: str) -> str:
    """An invoice number as written, unless a spreadsheet damaged it or it hides something."""
    turned_into_a_figure = re.fullmatch(r"[0-9]+([.,][0-9]+)?E\+[0-9]+", text, re.IGNORECASE)
    spreadsheet_error = re.match(r"#(N/A|REF!|VALUE!|NAME\?|NUM!|NULL!|DIV/0!)", text)
    hidden_characters = not "".join(text.split()).isprintable()
    if turned_into_a_figure or spreadsheet_error or hidden_characters:
        raise BadValue("bad_value", "was damaged, for example by a spreadsheet.")
    if len(text) > LONGEST_NUMBER:
        raise BadValue("bad_value", "is too long to be real.")
    return text
