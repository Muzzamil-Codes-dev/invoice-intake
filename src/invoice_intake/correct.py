"""What a person typed, put into a reading. The checks then run on it as on any other."""

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal

from invoice_intake.csv_reader import LABELS, parse_currency
from invoice_intake.model import (
    COLUMNS_SHIFTED,
    Invoice,
    Line,
    Reading,
    amount_field,
    description_field,
    reason,
    shipment_field,
)
from invoice_intake.values import (
    BadValue,
    number_key,
    parse_date,
    parse_money,
    parse_number,
    symbol_disagrees,
)


def apply_corrections(reading: Reading, corrections: dict[str, str]) -> Reading:
    """A new reading. Dates are typed as 2026-04-03 and amounts with a decimal point."""
    if not corrections:
        return reading
    _refuse_unknown_fields(reading.invoice, corrections)

    # Shifted columns made every value untrustworthy. Once a person is filling them in,
    # each value that is still missing has to be named.
    settled = {*corrections, COLUMNS_SHIFTED}
    # A number near the bank details that nobody could place stays, whatever is typed.
    problems = [
        problem
        for problem in reading.problems
        if problem.field not in settled or problem.code == "bank_unread"
    ]
    if reading.bank_unread and not corrections.get("bank_account", "").strip():
        message = (
            "The values on a row are in the wrong columns, so we could not read its bank details. "
            "Look for them in the original and type them here."
        )
        problems.append(reason("bank_unread", message, "bank_account"))

    def corrected[T](field: str, label: str, now: T | None, parse: Callable[[str], T]) -> T | None:
        """The typed value, or None if it is blank or unreadable. Otherwise what was there."""
        if field not in corrections:
            return now
        text = corrections[field].strip()
        if not text:
            return None
        try:
            return parse(text)
        except BadValue as error:
            problems.append(reason(error.code, f"The {label} {error.message}", field))
            return None

    invoice = reading.invoice
    currency = corrected("currency", LABELS["currency"], invoice.currency, parse_currency)

    def money(text: str) -> Decimal:
        if currency and symbol_disagrees(text, currency):
            raise BadValue("bad_value", f"does not match the currency {currency}.")
        return parse_money(text, ".")

    def corrected_line(n: int, line: Line) -> Line:
        amount = corrected(amount_field(n), f"amount on line {n}", line.amount, money)
        shipment = corrections.get(shipment_field(n), line.shipment_ref or "").strip()
        description = corrections.get(description_field(n), line.description).strip()
        return Line(shipment or None, description, amount)

    if "number" in corrections and not number_key(corrections["number"]):
        number = None
        problems.append(reason("missing_field", "There is no invoice number.", "number"))
    else:
        number = corrected("number", LABELS["number"], invoice.number, parse_number)

    new_invoice = replace(
        invoice,
        number=number,
        issued_on=corrected("issued_on", LABELS["issued_on"], invoice.issued_on, _iso_date),
        currency=currency,
        lines=tuple(corrected_line(n, line) for n, line in enumerate(invoice.lines, start=1)),
        subtotal=corrected("subtotal", LABELS["subtotal"], invoice.subtotal, money),
        tax=corrected("tax", LABELS["tax"], invoice.tax, money),
        total=corrected("total", LABELS["total"], invoice.total, money),
        bank_account=corrected("bank_account", LABELS["bank_account"], invoice.bank_account, str),
    )
    return replace(reading, invoice=new_invoice, problems=tuple(problems))


def _refuse_unknown_fields(invoice: Invoice, corrections: dict[str, str]) -> None:
    known = set(LABELS)
    for n in range(1, len(invoice.lines) + 1):
        known |= {shipment_field(n), description_field(n), amount_field(n)}
    for field in corrections:
        if field not in known:
            raise ValueError(f'This invoice has no field "{field}".')


def _iso_date(text: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        raise BadValue("bad_value", "is not a date written like 2026-04-03.")
    return parse_date(text, "ymd")
