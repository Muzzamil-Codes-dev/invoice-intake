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
    holds,
    is_half_a_number,
    is_named,
    is_whole,
    line_at,
    other_invoice,
    without_invoice_numbers,
)
from invoice_intake.left_over import (
    credit_note_in,
    no_invoice_in,
    other_amount,
    other_currency,
    other_invoice_date,
    other_number,
    reminder_in,
    writes_dates_otherwise,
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
    parse_money,
    parse_number,
    parse_written_date,
    symbol_disagrees,
)

MOST_LINES = 200
MOST_PLACES = 200  # where one value is looked for, so that no document keeps us busy for long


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
        # The order comes from the carrier's CSVs. A PDF from another program can differ.
        self.date_order = (
            None if date_order and writes_dates_otherwise(self.text, date_order) else date_order
        )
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
        self._look_for_more(invoice)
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
                and (field == "currency" or is_whole(self.text, start, end, is_amount))
                and is_named(self.text, field, start)
                and not (field == "number" and is_half_a_number(self.text, end))
                and self._is_with_its_shipment(start, shipment, is_amount)
            ):
                return start
        raise _NotThere

    def _is_with_its_shipment(self, start: int, shipment: str | None, is_amount: bool) -> bool:
        """False for a price or a description that stands beside another shipment, and for a
        price from elsewhere when the line of the shipment has one."""
        if shipment is None:
            return True
        beside = {item for item in self.shipments if holds(line_at(self.text, start), item)}
        if beside or not is_amount:
            return not beside or shipment in beside
        return not any(
            holds(line, shipment) and other_amount(line, ()) is not None for line in self.lines
        )

    def _look_for_more(self, invoice: Invoice) -> None:
        """What the document says besides the answer, which a model may have left out."""
        text = self.text
        if credit_note_in(text) and not (invoice.total and invoice.total < 0):
            message = "The document speaks of a credit note, but its total is not below zero."
            self.problems.append(reason("credit_note", message))
        if word := no_invoice_in(text) or reminder_in(text):
            self._also(f'The document says "{word}", so it may not be an invoice.')
        if other := other_number(text, self.shipments):
            self._also(f"The document also names {other}, which is on none of these lines.")
        if invoice.number:
            named_like_it = {invoice.number} if re.search(r"[A-Za-z]", invoice.number) else set()
            if other := other_invoice(text, {invoice.number}) or other_number(text, named_like_it):
                self._also(f"The document also names invoice {other}.")
        if invoice.currency and (other := other_currency(text, invoice.currency)):
            self._also(f"The document also uses {other}, and not only {invoice.currency}.")
        if invoice.issued_on and (
            day := other_invoice_date(text, invoice.issued_on, self.date_order)
        ):
            self._also(f"The document has another date, {day:%-d %B %Y}, that could be its own.")
        if invoice.total is not None and (other := other_amount(text, amounts_of(invoice))):
            self._also(f"The document also has the amount {other}, which is not in this invoice.")

    def _also(self, message: str) -> None:
        self.problems.append(reason("also_says", message))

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
        lines = without_invoice_numbers(self.text, {number}).split("\n")
        explained = (*sent, *no_accounts(number, self.shipments))
        self.problems += unplaced_number(lines, explained, "document")
        return account, tuple(dict.fromkeys(sent))

    def _number(self, text: str) -> str:
        if any(holds(text, shipment) for shipment in self.shipments):
            raise BadValue("bad_value", "is the number of a shipment.")
        return parse_number(text)

    def _date(self, text: str) -> date:
        return parse_written_date(text, self.date_order)


def amounts_of(invoice: Invoice) -> set[Decimal]:
    amounts = [invoice.subtotal, invoice.tax, invoice.total, *(x.amount for x in invoice.lines)]
    return {amount for amount in amounts if amount is not None}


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
