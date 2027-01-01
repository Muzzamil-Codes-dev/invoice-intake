"""The shapes every other module passes around."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

Outcome = Literal["loaded", "needs_person", "duplicate", "rejected"]

# Every reason code, and whether a person may accept it with a note.
# The others have to be corrected, so no invoice contradicts itself in the database.
MAY_ACCEPT = {
    "missing_field": False,
    "bad_value": False,
    "ambiguous_date": False,
    "lines_do_not_add_up": False,
    "total_does_not_add_up": False,
    "carrier_unknown": False,
    "no_column_map": False,
    "not_read": False,  # a PDF or an email, and nobody could say what is in it
    "date_in_future": True,
    "shipment_unknown": True,
    "shipment_of_other_carrier": True,
    "shipment_already_billed": True,
    "price_differs": True,
    "bank_changed": True,
    "bank_unread": True,
    "credit_note": True,
    "also_says": True,  # a PDF or an email holds something that does not fit what was read
    "same_number_different_content": True,
    "unreadable_file": False,
    "empty_file": False,
}
REJECTED_CODES = {"unreadable_file", "empty_file"}

# The field of a problem that makes every value on a row untrustworthy.
COLUMNS_SHIFTED = "columns"


@dataclass(frozen=True)
class Line:
    shipment_ref: str | None
    description: str
    amount: Decimal | None


@dataclass(frozen=True)
class Invoice:
    carrier_id: str | None
    number: str | None
    issued_on: date | None
    currency: str | None
    lines: tuple[Line, ...]
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    bank_account: str | None


@dataclass(frozen=True)
class Reason:
    code: str
    message: str
    field: str | None
    may_accept: bool


@dataclass(frozen=True)
class SourceRow:
    number: int  # as a spreadsheet shows it, so the header is row 1
    cells: tuple[str, ...]


@dataclass(frozen=True)
class Reading:
    invoice: Invoice
    problems: tuple[Reason, ...]  # found while reading
    rows: tuple[SourceRow, ...] = ()
    sources: dict[str, tuple[int, int]] = field(default_factory=dict)  # field to row and column
    # Kept apart from the invoice, so that correcting the invoice cannot hide them.
    sent_banks: tuple[str, ...] = ()  # every account that the rows name
    bank_unread: bool = False  # a row whose columns shifted may name another


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    reasons: tuple[Reason, ...]
    duplicate_of: int | None


def reason(code: str, message: str, field: str | None = None) -> Reason:
    return Reason(code, message, field, MAY_ACCEPT[code])


def amount_field(line_number: int) -> str:
    return f"line {line_number} amount"


def shipment_field(line_number: int) -> str:
    return f"line {line_number} shipment"


def description_field(line_number: int) -> str:
    return f"line {line_number} description"


def nothing_read(carrier_id: str, problem: Reason) -> Reading:
    """For a whole file that stopped before any invoice could be read from it."""
    return Reading(Invoice(carrier_id, None, None, None, (), None, None, None, None), (problem,))
