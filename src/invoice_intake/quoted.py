"""A model's answer to a reading, believing only what is written in the document.

The model points at each value and copies it. Code finds those words in the text, and then reads
the value itself. A value that is not there, or only part of something longer, is not used.
"""

import re
from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal

from invoice_intake.answer import Answer, Quoted
from invoice_intake.bank_lines import accounts_in, unplaced_number
from invoice_intake.checks import bank_key
from invoice_intake.csv_reader import LABELS, parse_currency
from invoice_intake.find_in_text import as_written, holds, is_named, is_whole, line_at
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

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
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
        return nothing_read(carrier_id, reason("not_read", message))
    return _AnswerReading(answer, lines, carrier_id, date_order).reading()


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

        self._look_for_other_shipments()
        number = self._value("number", LABELS["number"], answer.number, self._number)
        bank_account, sent_banks = self._bank(number)
        invoice = Invoice(
            carrier_id=self.carrier_id,
            number=number if number_key(number or "") else None,
            issued_on=self._value("issued_on", LABELS["issued_on"], answer.issued_on, self._date),
            currency=currency,
            lines=tuple(invoice_lines),
            subtotal=amount("subtotal", LABELS["subtotal"], answer.subtotal),
            tax=amount("tax", LABELS["tax"], answer.tax),
            total=amount("total", LABELS["total"], answer.total),
            bank_account=bank_account,
        )
        return Reading(
            invoice=invoice,
            problems=tuple(self.problems),
            rows=tuple(SourceRow(n, (line,)) for n, line in enumerate(self.lines, start=1)),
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
        quotes = [match.span() for match in as_written(quote).finditer(self.text)]
        for match in as_written(value).finditer(self.text):
            start, end = match.span()
            in_quote = any(first <= start and end <= last for first, last in quotes)
            if (
                in_quote
                and is_whole(self.text, start, end, is_amount)
                and is_named(self.text, field, start)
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

    def _look_for_other_shipments(self) -> None:
        """A number that looks like our shipments, but is on none of the lines, means that the
        model left a line out, or that this is more than one invoice."""
        shapes = {
            re.sub(r"[0-9]+", lambda digits: f"[0-9]{{{len(digits[0])}}}", re.escape(item))
            for item in self.shipments
            if re.search(r"[A-Za-z]", item) and re.search(r"[0-9]", item)
        }
        for shape in shapes:
            for found in re.findall(rf"(?<![\w-]){shape}(?![\w-])", self.text):
                if found not in self.shipments:
                    message = f"The document also names {found}, which is on none of these lines."
                    self.problems.append(reason("bad_value", message, "lines"))
                    return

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
        found = accounts_in(self.lines)
        quoted = self.answer.bank_account
        account = self._value("bank_account", LABELS["bank_account"], quoted, str)
        if account is None and not any(item.field == "bank_account" for item in self.problems):
            by_key = {bank_key(item): item for item in found}
            if len(by_key) == 1:
                [account] = by_key.values()
                position = next(n for n, line in enumerate(self.lines, 1) if account in line)
                self.sources["bank_account"] = (position, 1)
        sent = (*found, *([account] if account else []))
        self.problems += unplaced_number(self.lines, (*sent, number), "document")
        return account, tuple(dict.fromkeys(sent))

    def _number(self, text: str) -> str:
        if any(holds(text, shipment) for shipment in self.shipments):
            raise BadValue("bad_value", "is the number of a shipment.")
        return parse_number(text)

    def _date(self, text: str) -> date:
        return _date(text, self.date_order)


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
    number = _MONTHS.index(month[:3].lower()) + 1
    return parse_date(f"{year}-{number:02d}-{int(day):02d}", "ymd")
