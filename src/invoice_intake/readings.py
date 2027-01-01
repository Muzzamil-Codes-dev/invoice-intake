"""From a stored file to the documents in it. Nothing is asked and nothing is saved here, so a
file reads the same each time somebody opens it."""

from collections.abc import Iterable
from dataclasses import replace
from typing import Literal

from invoice_intake.answer import SavedAnswer
from invoice_intake.bank_lines import find_accounts, unplaced_number
from invoice_intake.checks import bank_key
from invoice_intake.csv_reader import ColumnMap, Unreadable, read_csv
from invoice_intake.document_text import Part, SplitFile, split
from invoice_intake.find_in_text import without_invoice_number
from invoice_intake.layout import fits_another_delimiter
from invoice_intake.model import Reading, SourceRow, nothing_read, reason
from invoice_intake.quoted import no_accounts, not_read, other_invoice, read_answer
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
    readings: list[tuple[Part, Reading]] = []
    for position, part in enumerate(document.parts):
        # There are no answers if we did not know the carrier yet when the file came in.
        saved = file.answers[position] if position < len(file.answers) else None
        if part.kind == "csv":
            attached = _read_attached_csv(part.data, carrier_id, file.column_map)
            readings += [(part, reading) for reading in attached]
        else:
            readings.append((part, _read_text(part, saved, carrier_id, file.column_map)))
    return _with_the_rest(readings, document)


def _with_the_rest(readings: list[tuple[Part, Reading]], document: SplitFile) -> list[Reading]:
    """Each invoice, with what the email and the other files in it say."""
    numbers = {reading.invoice.number for _, reading in readings}
    complete = []
    for part, reading in readings:
        reading = _with_other_text(reading, "email", document.covering, numbers)
        for other in document.parts:  # a letter about a new bank can be a file of its own
            if other is not part:
                reading = _with_other_text(reading, "other file", other.lines, numbers)
        complete.append(reading)
    return _with_other_invoices(complete, document.covering)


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
        return not_read(carrier_id, message, part.lines)
    order = column_map.date_order if column_map else None
    reading = read_answer(saved.answer, part.lines, carrier_id, order)
    return _with_notes(reading, part.notes)


def _with_notes(reading: Reading, notes: Iterable[str]) -> Reading:
    found = tuple(reason("also_says", note) for note in notes)
    return replace(reading, problems=reading.problems + found)


def _with_other_text(
    reading: Reading,
    where: Literal["email", "other file"],
    lines: tuple[str, ...],
    numbers: Iterable[str | None],
) -> Reading:
    """An email can name a new account while the invoice attached to it looks as always.

    So a person gets to see that text below the invoice, and is pointed at the account in it.
    """
    invoice = reading.invoice
    if not invoice.lines or not lines:
        return reading
    accounts = find_accounts(lines)
    shipments = [line.shipment_ref or "" for line in invoice.lines]
    names = [account for account, _ in accounts]
    explained = (*reading.sent_banks, *names, *no_accounts(invoice.number, shipments))
    rest = "\n".join(lines)
    for number in numbers:
        rest = without_invoice_number(rest, number)
    unplaced = unplaced_number(rest.split("\n"), explained, where)

    known = {bank_key(account) for account in reading.sent_banks}
    new = [line for account, line in accounts if bank_key(account) not in known]
    if where == "other file" and not new and not unplaced:
        return reading

    last = max((row.number for row in reading.rows), default=0) + 1
    texts = (f"The {where} says:", *lines)
    below = tuple(SourceRow(n, (text,)) for n, text in enumerate(texts, start=last))
    sources = {**reading.sources, "bank_account": (last + new[0], 1)} if new else reading.sources
    return replace(
        reading,
        sent_banks=tuple(dict.fromkeys((*reading.sent_banks, *names))),
        problems=(*reading.problems, *unplaced),
        rows=reading.rows + below,
        sources=sources,
    )


def _with_other_invoices(readings: list[Reading], covering: tuple[str, ...]) -> list[Reading]:
    """An invoice typed into an email beside an attached one would otherwise be overlooked."""
    numbers = {reading.invoice.number for reading in readings}
    other = other_invoice("\n".join(covering), numbers)
    if other is None or not any(reading.invoice.lines for reading in readings):
        return readings
    note = f"The email also names invoice {other}, which is not one of its files."
    return [
        _with_notes(reading, [note]) if reading.invoice.lines else reading for reading in readings
    ]
