"""One file, start to finish: read it, check it, decide, and record the result."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from psycopg.pq import TransactionStatus

from invoice_intake.checks import PRICE_TOLERANCE, check
from invoice_intake.csv_reader import ColumnMap, Unreadable, read_csv
from invoice_intake.decide import decide
from invoice_intake.layout import fits_another_delimiter
from invoice_intake.model import Decision, Reading, nothing_read, reason
from invoice_intake.store import Connection, Store


@dataclass(frozen=True)
class FileResult:
    file_id: int
    documents: list[Decision]
    numbers: list[str | None]  # the invoice number of each document, for showing to people


def load_file(
    conn: Connection,
    data: bytes,
    name: str,
    carrier_id: str,
    today: date,
    tolerance: Decimal = PRICE_TOLERANCE,
) -> FileResult:
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("load_file needs its own transaction, and one is already open.")

    # All or nothing: a crash part of the way through leaves no trace of the file.
    with conn.transaction():
        store = Store(conn)
        carrier_known = store.lock_carrier(carrier_id)
        column_map = store.column_map(carrier_id)
        file_id = store.save_file(data, name, carrier_id, column_map)
        return record(store, file_id, carrier_id, carrier_known, column_map, data, today, tolerance)


def record(
    store: Store,
    file_id: int,
    carrier_id: str,
    carrier_known: bool,
    column_map: ColumnMap | None,
    data: bytes,
    today: date,
    tolerance: Decimal,
) -> FileResult:
    """Read a stored file and record what happens to each document. Needs a transaction."""
    readings = read(data, carrier_id, carrier_known, column_map)
    decisions = []
    for position, reading in enumerate(readings, start=1):
        # Decided one at a time, so the second invoice in a file sees the first as loaded.
        decision = judge(store, reading, file_id, position, carrier_id, today, tolerance)
        store.save_document(file_id, position, reading, decision)
        decisions.append(decision)
    return FileResult(file_id, decisions, [reading.invoice.number for reading in readings])


def read(
    data: bytes, carrier_id: str, carrier_known: bool, column_map: ColumnMap | None
) -> list[Reading]:
    """Every document in the file. A file that cannot be read is one document with the reason."""
    if not carrier_known:
        message = f'"{carrier_id}" is not a carrier we know.'
        return [nothing_read(carrier_id, reason("carrier_unknown", message, "carrier"))]
    if column_map is None:
        message = "Nobody has set up how to read this carrier's files yet."
        return [nothing_read(carrier_id, reason("no_column_map", message))]
    try:
        return read_csv(data, carrier_id, column_map)
    except Unreadable as error:
        if error.code == "unreadable_file" and fits_another_delimiter(data, column_map):
            message = "The columns are separated in another way than in the saved layout."
            return [nothing_read(carrier_id, reason("no_column_map", message))]
        return [nothing_read(carrier_id, reason(error.code, error.message))]


def judge(
    store: Store,
    reading: Reading,
    file_id: int,
    position: int,
    carrier_id: str,
    today: date,
    tolerance: Decimal,
) -> Decision:
    """Check one document against what the database knows now, and decide."""
    invoice = reading.invoice
    if not invoice.lines:  # the whole file stopped, so there is no invoice to check
        return decide(reading, [], None)
    before = store.loaded_before(file_id, position, invoice)
    if before is not None:  # even if that invoice was corrected or replaced since
        return Decision("duplicate", (), before)
    earlier = store.find_invoice(carrier_id, invoice.number) if invoice.number else None
    reference = store.reference_for(
        carrier_id,
        [line.shipment_ref for line in invoice.lines if line.shipment_ref],
        ignoring=earlier.invoice_id if earlier else None,
    )
    return decide(reading, check(invoice, reference, today, tolerance, reading.sent_banks), earlier)
