"""One outcome for each invoice, from what reading and checking found."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from invoice_intake.checks import bank_key, shipment_key
from invoice_intake.model import (
    COLUMNS_SHIFTED,
    REJECTED_CODES,
    Decision,
    Invoice,
    Reading,
    Reason,
    reason,
)
from invoice_intake.values import number_key


@dataclass(frozen=True)
class Earlier:
    """The active invoice with the same carrier and number."""

    invoice_id: int
    invoice: Invoice


def decide(reading: Reading, reasons: list[Reason], earlier: Earlier | None) -> Decision:
    found = _all_reasons(reading, reasons)
    if any(item.code in REJECTED_CODES for item in found):
        return Decision("rejected", tuple(found), None)

    if earlier:
        is_same = not reading.problems and _same_content(reading.invoice, earlier.invoice)
        if is_same and not _names_a_new_bank(reading, found, earlier.invoice):
            # Reasons such as "already billed" only echo the first copy, so they are left out.
            return Decision("duplicate", (), earlier.invoice_id)
        message = (
            f"We already have invoice {earlier.invoice.number} from this carrier "
            f"(record {earlier.invoice_id}), and this one does not match it."
        )
        found.append(reason("same_number_different_content", message, "number"))

    return Decision("needs_person" if found else "loaded", tuple(found), None)


def _names_a_new_bank(reading: Reading, found: list[Reason], earlier: Invoice) -> bool:
    """The same invoice can be sent again with an email about a new account around it."""
    others = {bank_key(account) for account in reading.sent_banks} - {
        bank_key(earlier.bank_account)
    }
    return bool(others) and any(item.code == "bank_changed" for item in found)


def _all_reasons(reading: Reading, reasons: list[Reason]) -> list[Reason]:
    """A value that could not be read is not also reported as missing, and a new account that we
    did find not also as one that we could not read."""
    unread = {problem.field for problem in reading.problems}
    is_new = bool(reading.sent_banks) and any(item.code == "bank_changed" for item in reasons)
    return [item for item in reading.problems if not (is_new and item.code == "bank_unread")] + [
        item
        for item in reasons
        if item.code != "missing_field" or not unread & {item.field, COLUMNS_SHIFTED}
    ]


def _same_content(a: Invoice, b: Invoice) -> bool:
    return (
        a.carrier_id == b.carrier_id
        and number_key(a.number or "") == number_key(b.number or "")
        and a.issued_on == b.issued_on
        and a.currency == b.currency
        and (a.subtotal, a.tax, a.total) == (b.subtotal, b.tax, b.total)
        and bank_key(a.bank_account) == bank_key(b.bank_account)
        and _line_counts(a) == _line_counts(b)
    )


def _line_counts(invoice: Invoice) -> Counter[tuple[str, str, Decimal | None]]:
    """Lines in any order, but a line that appears twice counts twice."""
    return Counter(
        (
            shipment_key(line.shipment_ref or ""),
            line.description.strip().casefold(),
            line.amount,
        )
        for line in invoice.lines
    )
