"""One file, start to finish: read it, check it, decide, and record the result."""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from psycopg.pq import TransactionStatus

from invoice_intake.bank_lines import accounts_in, has_other_account
from invoice_intake.checks import PRICE_TOLERANCE, bank_key, check
from invoice_intake.csv_reader import ColumnMap, Unreadable, read_csv
from invoice_intake.decide import decide
from invoice_intake.document_text import Kind, Part, kind_of, split
from invoice_intake.layout import fits_another_delimiter
from invoice_intake.model import Decision, Reading, SourceRow, nothing_read, reason
from invoice_intake.quoted import read_answer
from invoice_intake.reader import NoAnswer, Reader, SavedAnswer
from invoice_intake.store import Connection, Store, StoredFile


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


def read(file: StoredFile, carrier_known: bool) -> list[Reading]:
    """Every document in the file. A file that cannot be read is one document with the reason."""
    carrier_id = file.carrier_id
    if not carrier_known:
        message = f'"{carrier_id}" is not a carrier we know.'
        return [nothing_read(carrier_id, reason("carrier_unknown", message, "carrier"))]
    if file.kind == "csv":
        return _read_csv(file.content, carrier_id, file.column_map)
    try:
        document = split(file.content, file.kind)
    except Unreadable as error:
        return [nothing_read(carrier_id, reason(error.code, error.message))]
    readings = []
    for position, part in enumerate(document.parts):
        # There are no answers if we did not know the carrier yet when the file came in.
        saved = file.answers[position] if position < len(file.answers) else None
        if part.kind == "csv":
            readings += _read_attached_csv(part.data, carrier_id, file.column_map)
        else:
            readings.append(_read_text(part, saved, carrier_id, file.column_map))
    return [_with_covering_text(reading, document.covering) for reading in readings]


def _read_csv(data: bytes, carrier_id: str, column_map: ColumnMap | None) -> list[Reading]:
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


def _read_attached_csv(data: bytes, carrier_id: str, column_map: ColumnMap | None) -> list[Reading]:
    readings = _read_csv(data, carrier_id, column_map)
    if any(item.code == "no_column_map" for item in readings[0].problems):
        message = "The attached CSV has a layout we do not know. Save it and send it by itself."
        return [nothing_read(carrier_id, reason("not_read", message))]
    return readings


def _read_text(
    part: Part, saved: SavedAnswer | None, carrier_id: str, column_map: ColumnMap | None
) -> Reading:
    if saved is None or saved.answer is None:
        problem = part.problem or (saved.problem if saved else None)
        message = problem or "Nobody has read this document yet. Please send it again."
        return nothing_read(carrier_id, reason("not_read", message))
    order = column_map.date_order if column_map else None
    return read_answer(saved.answer, part.lines, carrier_id, order)


def _with_covering_text(reading: Reading, covering: tuple[str, ...]) -> Reading:
    """An email can name a new account while the invoice attached to it looks as always.

    So a person gets to see the email below the invoice, and is pointed at the account in it.
    """
    if not reading.invoice.lines or not covering:
        return reading
    accounts = accounts_in(covering)
    sent_banks = tuple(dict.fromkeys((*reading.sent_banks, *accounts)))
    problems = reading.problems
    if has_other_account(covering, (*sent_banks, reading.invoice.number)):
        message = "The email has a number near its bank details that we could not place."
        problems += (reason("bank_unread", message, "bank_account"),)

    last = max((row.number for row in reading.rows), default=0)
    texts = ("The email says:", *covering)
    below = tuple(SourceRow(n, (text,)) for n, text in enumerate(texts, start=last + 1))
    sources = reading.sources
    known = {bank_key(account) for account in reading.sent_banks}
    new = [account for account in accounts if bank_key(account) not in known]
    if new:
        row = next(row for row in below if new[0] in row.cells[0])
        sources = {**sources, "bank_account": (row.number, 1)}
    return replace(
        reading,
        sent_banks=sent_banks,
        problems=problems,
        rows=reading.rows + below,
        sources=sources,
    )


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
