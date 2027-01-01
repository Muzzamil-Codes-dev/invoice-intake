"""A model's answer to a reading, believing only what is written in the document.

The model points at each value and copies it. Code finds those words in the text, and then reads
the value itself. A value that is not there, or only part of something longer, is not used.
"""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from itertools import islice

from invoice_intake.answer import Answer, Quoted
from invoice_intake.bank_lines import find_accounts, unplaced_number
from invoice_intake.checks import bank_key
from invoice_intake.csv_reader import LABELS, parse_currency
from invoice_intake.find_in_text import (
    as_written,
    currencies_in,
    holds,
    is_half_a_number,
    is_named,
    is_whole,
    line_at,
    named,
    without_invoice_number,
)
from invoice_intake.model import (
    Invoice,
    Line,
    Reading,
    Reason,
    SourceRow,
    amount_field,
    description_field,
    nothing_read,
    reason,
    shipment_field,
)
from invoice_intake.values import (
    CURRENCIES_FOR_SYMBOL,
    BadValue,
    DateOrder,
    DecimalMark,
    number_key,
    parse_date,
    parse_money,
    parse_number,
    symbol_disagrees,
)

MOST_LINES = 200
MOST_PLACES = 200  # where one value is looked for, so that no document keeps us busy for long

_CREDIT_NOTE = re.compile(r"\bcredit (?:note|memo)\b|\bgutschrift\b", re.IGNORECASE)
_NO_INVOICE = re.compile(
    r"\bpro[ -]?forma\b|\bnot an? (?:\w+ )?invoice\b|\bkeine rechnung\b|\bstatement of account\b"
    r"|\baccount statement\b|\breminder\b|\bmahnung\b|\bquotation\b|\bangebot\b",
    re.IGNORECASE,
)

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_GERMAN = {"mär": "mar", "mai": "may", "okt": "oct", "dez": "dec"}
_MONTH = (
    r"(jan(?:uary|uar)?|feb(?:ruary|ruar)?|mar(?:ch)?|märz|apr(?:il)?|may|mai|june?|juni|july?|juli"
    r"|aug(?:ust)?|sept?(?:ember)?|o[ck]t(?:ober)?|nov(?:ember)?|de[cz](?:ember)?)\.?"
)
_DAY_MONTH_YEAR = re.compile(rf"([0-9]{{1,2}})(?:st|nd|rd|th|\.)? {_MONTH},? ([0-9]{{4}})", re.I)
_MONTH_DAY_YEAR = re.compile(rf"{_MONTH} ([0-9]{{1,2}})(?:st|nd|rd|th)?,? ([0-9]{{4}})", re.I)


class _NotThere(Exception):
    """The document does not say this, or not as the model said."""


def read_answer(
    answer: Answer, lines: Sequence[str], carrier_id: str, date_order: DateOrder
) -> Reading:
    if answer.invoice_count != 1 or not 1 <= len(answer.lines) <= MOST_LINES:
        # An invoice without lines must never get as far as the checks: they would have nothing
        # to compare, and nothing would stop it.
        found = "no invoice" if answer.invoice_count < 1 or not answer.lines else "more than one"
        message = f"We found {found} in this document. We need exactly one in each."
        return not_read(carrier_id, message, lines)
    return _AnswerReading(answer, lines, carrier_id, date_order).reading()


def not_read(carrier_id: str, message: str, lines: Sequence[str] = ()) -> Reading:
    """The person who gets it still sees what it says."""
    return replace(nothing_read(carrier_id, reason("not_read", message)), rows=_rows(lines))


def _rows(lines: Sequence[str]) -> tuple[SourceRow, ...]:
    return tuple(SourceRow(n, (line,)) for n, line in enumerate(lines, start=1))


class _AnswerReading:
    def __init__(
        self, answer: Answer, lines: Sequence[str], carrier_id: str, date_order: DateOrder
    ) -> None:
        self.answer = answer
        self.lines = lines
        self.text = "\n".join(lines)
        self.carrier_id = carrier_id
        self.date_order = date_order
        self.problems: list[Reason] = []
        self.sources: dict[str, tuple[int, int]] = {}
        self.shipments = {
            " ".join(line.shipment.value.split()) for line in answer.lines if line.shipment
        } - {""}

    def reading(self) -> Reading:
        answer = self.answer
        mark = self._decimal_mark()
        currency = self._value("currency", LABELS["currency"], answer.currency, _currency)

        def money(text: str) -> Decimal:
            if currency and symbol_disagrees(text, currency):
                raise BadValue("bad_value", f"does not match the currency {currency}.")
            if mark is None:
                raise BadValue("bad_value", "could be read in two ways, such as 1.234 or 1,234.")
            return parse_money(text, mark)

        def amount(
            field: str, label: str, quoted: Quoted | None, shipment: str | None = None
        ) -> Decimal | None:
            return self._value(field, label, quoted, money, shipment, is_amount=True)

        invoice_lines = []
        for n, line in enumerate(answer.lines, start=1):
            shipment = self._value(
                shipment_field(n), f"shipment number on line {n}", line.shipment, str
            )
            description = self._value(
                description_field(n), f"description on line {n}", line.description, str, shipment
            )
            invoice_lines.append(
                Line(
                    shipment,
                    description or "",
                    amount(amount_field(n), f"amount on line {n}", line.amount, shipment),
                )
            )

        number = self._value("number", LABELS["number"], answer.number, self._number)
        bank_account, sent_banks = self._bank(number)
        total = amount("total", LABELS["total"], answer.total)
        invoice = Invoice(
            carrier_id=self.carrier_id,
            number=number if number_key(number or "") else None,
            issued_on=self._value("issued_on", LABELS["issued_on"], answer.issued_on, self._date),
            currency=currency,
            lines=tuple(invoice_lines),
            subtotal=amount("subtotal", LABELS["subtotal"], answer.subtotal),
            tax=amount("tax", LABELS["tax"], answer.tax),
            total=total,
            bank_account=bank_account,
        )
        self._look_for_more(invoice, mark)
        return Reading(
            invoice=invoice,
            problems=tuple(self.problems),
            rows=_rows(self.lines),
            sources=self.sources,
            sent_banks=sent_banks,
        )

    def _value[T](
        self,
        field: str,
        label: str,
        quoted: Quoted | None,
        parse: Callable[[str], T],
        shipment: str | None = None,
        is_amount: bool = False,
    ) -> T | None:
        """`shipment` is the one this has to stand with, for a price or a description."""
        if quoted is None or not quoted.value.strip():
            return None  # the checks say what is missing
        text = " ".join(quoted.value.split())
        try:
            start = self._find(field, text, quoted.quote, shipment, is_amount)
        except _NotThere:
            message = f"The {label} could not be found in the document, so we did not use it."
            self.problems.append(reason("bad_value", message, field))
            return None
        self.sources[field] = (self.text.count("\n", 0, start) + 1, 1)
        try:
            return parse(text)
        except BadValue as error:
            self.problems.append(reason(error.code, f"The {label} {error.message}", field))
            return None

    def _find(
        self, field: str, value: str, quote: str, shipment: str | None, is_amount: bool
    ) -> int:
        """Where the value starts in the document, inside the words the model quoted."""
        quotes = [
            match.span() for match in islice(as_written(quote).finditer(self.text), MOST_PLACES)
        ]
        for match in islice(as_written(value).finditer(self.text), MOST_PLACES):
            start, end = match.span()
            in_quote = any(first <= start and end <= last for first, last in quotes)
            if (
                in_quote
                and is_whole(self.text, start, end, is_amount)
                and is_named(self.text, field, start)
                and not (field == "number" and is_half_a_number(self.text, end))
                and self._is_with_its_shipment(start, shipment)
            ):
                return start
        raise _NotThere

    def _is_with_its_shipment(self, start: int, shipment: str | None) -> bool:
        """False for a price or a description that stands beside another shipment."""
        if shipment is None:
            return True
        beside = {item for item in self.shipments if holds(line_at(self.text, start), item)}
        return not beside or shipment in beside

    def _look_for_more(self, invoice: Invoice, mark: DecimalMark | None) -> None:
        """What the document says besides the answer, which a model may have left out."""
        if _CREDIT_NOTE.search(self.text) and not (invoice.total and invoice.total < 0):
            message = "The document calls itself a credit note, but its total is not below zero."
            self.problems.append(reason("credit_note", message))
        if found := _NO_INVOICE.search(self.text):
            self._also(f'The document says "{found.group()}", so it may not be an invoice.')
        if other := self._other_shipment():
            self._also(f"The document also names {other}, which is on none of these lines.")
        if invoice.number and (other := other_invoice(self.text, {invoice.number})):
            self._also(f"The document also names invoice {other}.")
        if invoice.currency:
            for written, codes in currencies_in(self.text):
                if invoice.currency not in codes:
                    self._also(
                        f"The document also uses {written}, and not only {invoice.currency}."
                    )
        if invoice.total is not None and mark and self._has_other_total(invoice.total, mark):
            self._also("The document has more than one total, and they are not the same.")

    def _also(self, message: str) -> None:
        self.problems.append(reason("also_says", message))

    def _other_shipment(self) -> str | None:
        """A number that looks like those of our shipments, but is on none of the lines."""
        for shape in {_shape(item) for item in self.shipments if re.search(r"[0-9]", item)}:
            for found in re.finditer(rf"(?<![\w-]){shape}(?![\w-])", self.text):
                if found.group() not in self.shipments:
                    return found.group()
        return None

    def _has_other_total(self, total: Decimal, mark: DecimalMark) -> bool:
        for written in named(self.text, "total"):
            if not re.search(r"[.,][0-9]{2}\Z", written):
                continue  # a day or a count
            try:
                if parse_money(written, mark) != abs(total):
                    return True
            except BadValue:
                continue
        return False

    def _decimal_mark(self) -> DecimalMark | None:
        """Worked out from all the amounts together. None if they do not settle it."""
        answer = self.answer
        quoted = [line.amount for line in answer.lines] + [
            answer.subtotal,
            answer.tax,
            answer.total,
        ]
        texts = [item.value for item in quoted if item]
        marks = {match[1] for text in texts if (match := re.search(r"([.,])[0-9]{2}\b(?!.)", text))}
        if len(marks) == 1:
            return "," if marks == {","} else "."
        if marks or any(re.search(r"[.,]", text) for text in texts):
            return None
        return "."

    def _bank(self, number: str | None) -> tuple[str | None, tuple[str, ...]]:
        """The account on the invoice, and every account in the document."""
        found = find_accounts(self.lines)
        quoted = self.answer.bank_account
        account = self._value("bank_account", LABELS["bank_account"], quoted, str)
        if account is None and not any(item.field == "bank_account" for item in self.problems):
            by_key = {bank_key(item): (item, line) for item, line in found}
            if len(by_key) == 1:
                [(account, line)] = by_key.values()
                self.sources["bank_account"] = (line, 1)
        sent = (*(item for item, _ in found), *([account] if account else []))
        lines = without_invoice_number(self.text, number).split("\n")
        explained = (*sent, *no_accounts(number, self.shipments))
        self.problems += unplaced_number(lines, explained, "document")
        return account, tuple(dict.fromkeys(sent))

    def _number(self, text: str) -> str:
        if any(holds(text, shipment) for shipment in self.shipments):
            raise BadValue("bad_value", "is the number of a shipment.")
        return parse_number(text)

    def _date(self, text: str) -> date:
        return _date(text, self.date_order)


def _shape(item: str) -> str:
    """NF-20004 becomes a pattern for NF- and any digits. Without a letter to go by, it is only
    for as many digits."""
    digits = "[0-9]+" if re.search(r"[A-Za-z]", item) else None
    return re.sub(r"[0-9]+", lambda run: digits or f"[0-9]{{{len(run[0])}}}", re.escape(item))


def other_invoice(text: str, known: set[str | None]) -> str | None:
    """The number of an invoice in the text that is not one of these."""
    keys = {number_key(number) for number in known if number}
    return next((item for item in named(text, "number") if number_key(item) not in keys), None)


def no_accounts(number: str | None, shipments: Iterable[str]) -> tuple[str, ...]:
    """Numbers that explain themselves. One without a letter could be a bank account as well."""
    return tuple(item for item in (number, *shipments) if item and re.search(r"[A-Za-z]", item))


def _currency(text: str) -> str:
    codes = CURRENCIES_FOR_SYMBOL.get(text)
    if codes is None:
        return parse_currency(text)
    if len(codes) > 1:
        raise BadValue("bad_value", f'is only written as "{text}", which several countries use.')
    return next(iter(codes))


def _date(text: str, order: DateOrder) -> date:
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
