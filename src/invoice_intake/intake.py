"""One file, start to finish: read it, check it, decide, and record the result."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from psycopg.pq import TransactionStatus

from invoice_intake.answer import SavedAnswer
from invoice_intake.checks import PRICE_TOLERANCE, check
from invoice_intake.csv_reader import Unreadable
from invoice_intake.decide import decide
from invoice_intake.document_text import Kind, Part, kind_of, split
from invoice_intake.model import Decision, Reading
from invoice_intake.reader import NoAnswer, Reader
from invoice_intake.readings import read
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
    reader: Reader | None = None,
) -> FileResult:
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("load_file needs its own transaction, and one is already open.")

    # Asked before the transaction, because a model can take a minute and others would wait.
    kind = kind_of(data, name)
    answers = ask(Store(conn), data, kind, carrier_id, reader)

    # All or nothing: a crash part of the way through leaves no trace of the file.
    with conn.transaction():
        store = Store(conn)
        store.lock_carrier(carrier_id)
        file_id = store.save_file(
            data, name, carrier_id, store.column_map(carrier_id), kind, answers
        )
        return record(store, file_id, today, tolerance)


def ask(
    store: Store, data: bytes, kind: Kind, carrier_id: str, reader: Reader | None
) -> list[SavedAnswer | None]:
    """An answer for each part that needs one. The same file is only asked about once."""
    if kind == "csv" or not store.reference_for(carrier_id, []).carrier_known:
        return []
    try:
        parts = split(data, kind).parts
    except Unreadable:
        return []  # read() says so again, where it is recorded
    before = store.answers_before(data, kind)
    if before and all(
        saved is None or reader is None or saved.reader == reader.name for saved in before
    ):
        return before
    return [
        _ask_about(part, reader) if part.kind == "text" and not part.problem else None
        for part in parts
    ]


def _ask_about(part: Part, reader: Reader | None) -> SavedAnswer:
    if reader is None:
        return SavedAnswer("none", None, "No model is connected, so nobody has read this.")
    try:
        reply = reader.read("\n".join(part.lines))
    except NoAnswer as error:
        return SavedAnswer(reader.name, None, str(error))
    return SavedAnswer(reader.name, reply.answer, None, reply.input_tokens, reply.output_tokens)


def record(store: Store, file_id: int, today: date, tolerance: Decimal) -> FileResult:
    """Read a stored file and record what happens to each document. Needs a transaction."""
    file = store.file(file_id)
    readings = read(file, store.reference_for(file.carrier_id, []).carrier_known)
    decisions = []
    for position, reading in enumerate(readings, start=1):
        # Decided one at a time, so the second invoice in a file sees the first as loaded.
        decision = judge(store, reading, file_id, position, file.carrier_id, today, tolerance)
        store.save_document(file_id, position, reading, decision)
        decisions.append(decision)
    return FileResult(file_id, decisions, [reading.invoice.number for reading in readings])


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
