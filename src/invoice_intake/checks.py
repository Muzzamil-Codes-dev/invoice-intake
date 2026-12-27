"""Every check on an invoice. Each one that fails adds a reason, and all reasons are returned."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from invoice_intake.model import Invoice, Line, Reason, amount_field, reason, shipment_field
from invoice_intake.values import number_key

PRICE_TOLERANCE = Decimal("0.50")
LONGEST_SHIPMENT = 100
DAYS_OF_GRACE = timedelta(days=1)  # a carrier's clock can be a day ahead of ours


@dataclass(frozen=True)
class Shipment:
    ref: str
    carrier_id: str
    agreed_price: Decimal
    currency: str


@dataclass(frozen=True)
class Reference:
    """What we have on file for the carrier of one invoice."""

    carrier_bank: str | None
    carrier_known: bool
    shipments: dict[str, Shipment]  # by shipment_key
    billed: frozenset[str] = frozenset()  # shipment_keys on any loaded invoice, ours or not


def shipment_key(ref: str) -> str:
    return ref.strip().upper()


def bank_key(account: str | None) -> str:
    """The form used to compare bank details. Empty when there are none."""
    return "".join((account or "").split()).upper()


def check(
    invoice: Invoice,
    ref: Reference,
    today: date,
    tolerance: Decimal,
    sent_banks: tuple[str, ...] = (),
) -> list[Reason]:
    """`sent_banks` are the accounts in the file itself, whatever a person typed since."""
    reasons = _missing_fields(invoice) + _sums(invoice)

    if invoice.issued_on and invoice.issued_on > today + DAYS_OF_GRACE:
        message = f"The invoice date, {invoice.issued_on:%-d %B %Y}, is in the future."
        reasons.append(reason("date_in_future", message, "issued_on"))
    if invoice.total is not None and invoice.total < 0:
        message = f"The total is {_money(invoice.total)}, so this is a credit note."
        reasons.append(reason("credit_note", message, "total"))

    if not ref.carrier_known:
        message = "We do not know this carrier."
        return [*reasons, reason("carrier_unknown", message, "carrier_id")]
    return reasons + _bank(invoice, ref, sent_banks) + _shipments(invoice, ref, tolerance)


def _missing_fields(invoice: Invoice) -> list[Reason]:
    missing = []
    if not number_key(invoice.number or ""):
        missing.append(("number", "There is no invoice number."))
    if invoice.issued_on is None:
        missing.append(("issued_on", "There is no invoice date."))
    if not invoice.currency:
        missing.append(("currency", "There is no currency."))
    if invoice.subtotal is None:
        missing.append(("subtotal", "There is no subtotal."))
    if invoice.tax is None:
        missing.append(("tax", "There is no tax amount."))
    if invoice.total is None:
        missing.append(("total", "There is no total."))
    if not invoice.lines:
        missing.append(("lines", "The invoice has no lines."))
    for n, line in enumerate(invoice.lines, start=1):
        if not shipment_key(line.shipment_ref or ""):
            missing.append((shipment_field(n), f"Line {n} has no shipment number."))
        if line.amount is None:
            missing.append((amount_field(n), f"Line {n} has no amount."))
    return [reason("missing_field", message, field) for field, message in missing]


def _sums(invoice: Invoice) -> list[Reason]:
    reasons = []
    amounts = [line.amount for line in invoice.lines if line.amount is not None]
    every_amount_known = bool(invoice.lines) and len(amounts) == len(invoice.lines)
    subtotal, tax, total = invoice.subtotal, invoice.tax, invoice.total

    if every_amount_known and subtotal is not None and sum(amounts) != subtotal:
        added = _money(sum(amounts, Decimal(0)))
        message = f"The lines add up to {added}, but the subtotal says {_money(subtotal)}."
        reasons.append(reason("lines_do_not_add_up", message, "subtotal"))
    if subtotal is not None and tax is not None:
        opposite_signs = subtotal * tax < 0
        if opposite_signs or abs(tax) > abs(subtotal):
            message = f"Tax of {_money(tax)} cannot be right on a subtotal of {_money(subtotal)}."
            reasons.append(reason("bad_value", message, "tax"))
    if subtotal is not None and tax is not None and total is not None and subtotal + tax != total:
        added = _money(subtotal + tax)
        message = f"The subtotal plus tax is {added}, but the total says {_money(total)}."
        reasons.append(reason("total_does_not_add_up", message, "total"))
    return reasons


def _bank(invoice: Invoice, ref: Reference, sent_banks: tuple[str, ...]) -> list[Reason]:
    """The message never repeats an account, because reasons are shown and stored."""
    on_invoice, on_file = bank_key(invoice.bank_account), bank_key(ref.carrier_bank)
    if not on_invoice or on_invoice == on_file:
        if all(bank_key(account) == on_file for account in sent_banks):
            return []
        # Typing over them must not be a quiet way past this check.
        message = "The file came with bank details that are not the ones we have on file."
    elif on_file:
        message = "The bank details are not the ones we have on file for this carrier."
    else:
        message = "The invoice has bank details, but we have none on file for this carrier."
    return [reason("bank_changed", message, "bank_account")]


def _shipments(invoice: Invoice, ref: Reference, tolerance: Decimal) -> list[Reason]:
    reasons = []
    seen: set[str] = set()
    for n, line in enumerate(invoice.lines, start=1):
        key = shipment_key(line.shipment_ref or "")
        if not key:
            continue
        if len(key) > LONGEST_SHIPMENT:
            message = f"The shipment number on line {n} is too long to be real."
            reasons.append(reason("bad_value", message, shipment_field(n)))
            continue
        shipment = ref.shipments.get(key)
        if shipment and shipment.carrier_id != invoice.carrier_id:
            message = f"Shipment {key} on line {n} does not belong to this carrier."
            reasons.append(reason("shipment_of_other_carrier", message, shipment_field(n)))
        if shipment is None:
            message = f"We have no shipment {key}, which is on line {n}."
            reasons.append(reason("shipment_unknown", message, shipment_field(n)))
        if key in seen:
            message = f"Shipment {key} is on this invoice more than once, again on line {n}."
            reasons.append(reason("shipment_already_billed", message, shipment_field(n)))
        elif key in ref.billed:
            message = f"Shipment {key} on line {n} was already billed on another invoice."
            reasons.append(reason("shipment_already_billed", message, shipment_field(n)))
        seen.add(key)

        if shipment:
            reasons += _price(n, line, invoice, shipment, tolerance)
    return reasons


def _price(
    n: int, line: Line, invoice: Invoice, shipment: Shipment, tolerance: Decimal
) -> list[Reason]:
    currency, is_own = invoice.currency, shipment.carrier_id == invoice.carrier_id
    if line.amount is None or not currency:
        return []
    difference = abs(line.amount - shipment.agreed_price)
    if currency == shipment.currency and difference <= tolerance:
        return []
    message = f"Line {n} charges {_money(line.amount)} {currency}, "
    if is_own:
        message += f"but the agreed price is {_money(shipment.agreed_price)} {shipment.currency}."
    else:  # what we agreed with another carrier is nobody else's business
        # The view assistant.document_reasons tells the two apart by "but the agreed price is".
        message += "which is not what we agreed for this shipment."
    return [reason("price_differs", message, amount_field(n))]


def _money(amount: Decimal) -> str:
    return f"{amount:,.2f}"
