"""From a stored file to the documents in it. Nothing is asked and nothing is saved here, so a
file reads the same each time somebody opens it."""

from dataclasses import replace

from invoice_intake.answer import SavedAnswer
from invoice_intake.bank_lines import accounts_in, unplaced_number
from invoice_intake.checks import bank_key
from invoice_intake.csv_reader import ColumnMap, Unreadable, read_csv
from invoice_intake.document_text import Part, split
from invoice_intake.layout import fits_another_delimiter
from invoice_intake.model import Reading, SourceRow, nothing_read, reason
from invoice_intake.quoted import read_answer
from invoice_intake.store import StoredFile


def read(file: StoredFile, carrier_known: bool) -> list[Reading]:
    """Every document in the file. A file that cannot be read is one document with the reason."""
    carrier_id = file.carrier_id
    if not carrier_known:
        message = f'"{carrier_id}" is not a carrier we know.'
        if file.kind != "csv":  # only a CSV can be read again, because nobody was asked about this
            message += " Reject this one, and send it again under the right carrier."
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
    unplaced = unplaced_number(covering, (*sent_banks, reading.invoice.number), "email")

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
        problems=(*reading.problems, *unplaced),
        rows=reading.rows + below,
        sources=sources,
    )
