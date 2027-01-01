"""From a stored file to the documents in it. Nothing is asked and nothing is saved here, so a
file reads the same each time somebody opens it."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from invoice_intake.answer import SavedAnswer
from invoice_intake.bank_lines import find_accounts, unplaced_number
from invoice_intake.checks import bank_key
from invoice_intake.csv_reader import ColumnMap, Unreadable, read_csv
from invoice_intake.document_text import Part, SplitFile, decoded, split
from invoice_intake.find_in_text import without_invoice_numbers
from invoice_intake.layout import fits_another_delimiter
from invoice_intake.left_over import (
    credit_note_in,
    no_invoice_in,
    other_amount,
    other_number_or_invoice,
)
from invoice_intake.model import Invoice, Reading, Reason, SourceRow, nothing_read, reason
from invoice_intake.quoted import amounts_of, no_accounts, not_read, read_answer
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
            attached = _read_attached_csv(part, carrier_id, file.column_map)
            readings += [(part, reading) for reading in attached]
        else:
            readings.append((part, _read_text(part, saved, carrier_id, file.column_map)))
    return _with_the_rest(readings, document)


def _with_the_rest(readings: list[tuple[Part, Reading]], document: SplitFile) -> list[Reading]:
    """Each invoice, with what the email and the other files in it say."""
    everything = [reading for _, reading in readings]
    email = _Around.of("email", document.covering, everything)
    notes = _about_the_email(document.covering, [r.invoice for r in everything if r.invoice.lines])
    others = [
        (part, _Around.of("other file", part.lines, everything))
        for part in document.parts
        if len(document.parts) > 1 and _may_be_a_letter(part, readings)
    ]
    complete = []
    for own, reading in readings:
        if reading.invoice.lines:
            reading = _with_notes(email.added_to(reading), notes)
            for part, other in others:
                if part is not own and other.has_a_new_bank(reading):
                    reading = other.added_to(reading)
        complete.append(reading)
    return complete


def _may_be_a_letter(part: Part, readings: list[tuple[Part, Reading]]) -> bool:
    """A letter about a new bank can be a file of its own. A CSV with invoices in it is none."""
    has_invoices = any(reading.invoice.lines for own, reading in readings if own is part)
    return part.kind != "csv" or not has_invoices


def _about_the_email(covering: tuple[str, ...], invoices: list[Invoice]) -> list[str]:
    """What the text around the invoices says that is in none of them."""
    text = "\n".join(covering)
    notes = []
    if word := no_invoice_in(text):
        notes.append(f'The email says "{word}", so this may not be an invoice.')
    if credit_note_in(text) and any((invoice.total or 0) >= 0 for invoice in invoices):
        notes.append("The email speaks of a credit note, but there is an invoice in it.")
    numbers = {invoice.number for invoice in invoices if invoice.number}
    shipments = {x.shipment_ref for invoice in invoices for x in invoice.lines if x.shipment_ref}
    if other := other_number_or_invoice(text, numbers, shipments):
        notes.append(f"The email also names {other}, which is not in the invoice.")
    amounts = set().union(*map(amounts_of, invoices))
    amounts.add(sum((invoice.total or Decimal(0) for invoice in invoices), Decimal(0)))
    if other := other_amount(text, amounts):
        notes.append(f"The email also has the amount {other}, which is not in the invoice.")
    return notes


@dataclass(frozen=True)
class _Around:
    """A text beside the invoices, searched once for bank details however many there are."""

    where: Literal["email", "other file"]
    lines: tuple[str, ...]
    accounts: tuple[tuple[str, int], ...]
    unplaced: tuple[Reason, ...]

    @classmethod
    def of(
        cls, where: Literal["email", "other file"], lines: tuple[str, ...], readings: list[Reading]
    ) -> "_Around":
        accounts = tuple(find_accounts(lines))
        explained = [account for account, _ in accounts]
        for reading in readings:
            shipments = [line.shipment_ref or "" for line in reading.invoice.lines]
            explained += [*reading.sent_banks, *no_accounts(reading.invoice.number, shipments)]
        numbers = {reading.invoice.number for reading in readings}
        rest = without_invoice_numbers("\n".join(lines), numbers).split("\n")
        return cls(where, lines, accounts, unplaced_number(rest, explained, where))

    def _new_in(self, reading: Reading) -> list[int]:
        known = {bank_key(account) for account in reading.sent_banks}
        return [line for account, line in self.accounts if bank_key(account) not in known]

    def has_a_new_bank(self, reading: Reading) -> bool:
        return bool(self.unplaced or self._new_in(reading))

    def added_to(self, reading: Reading) -> Reading:
        """An email can name a new account while the invoice attached to it looks as always.

        So a person gets to see that text below the invoice, and is pointed at the account in it.
        """
        if not self.lines:
            return reading
        last = max((row.number for row in reading.rows), default=0) + 1
        texts = (f"The {self.where} says:", *self.lines)
        below = tuple(SourceRow(n, (text,)) for n, text in enumerate(texts, start=last))
        sources = dict(reading.sources)
        if new := self._new_in(reading):
            sources["bank_account"] = (last + new[0], 1)
        names = (account for account, _ in self.accounts)
        return replace(
            reading,
            sent_banks=tuple(dict.fromkeys((*reading.sent_banks, *names))),
            problems=(*reading.problems, *self.unplaced),
            rows=reading.rows + below,
            sources=sources,
        )


def _read_csv(data: bytes, carrier_id: str, column_map: ColumnMap | None) -> list[Reading]:
    if column_map is None:
        message = "Nobody has set up how to read this carrier's files yet."
        return [nothing_read(carrier_id, reason("no_column_map", message))]
    try:
        return _with_unused_columns(read_csv(data, carrier_id, column_map), data)
    except Unreadable as error:
        if error.code == "unreadable_file" and fits_another_delimiter(data, column_map):
            message = "The columns are separated in another way than in the saved layout."
            return [nothing_read(carrier_id, reason("no_column_map", message))]
        return [nothing_read(carrier_id, reason(error.code, error.message))]


def _with_unused_columns(readings: list[Reading], data: bytes) -> list[Reading]:
    """A note such as "our new bank is ..." can be in a column that the layout leaves out."""
    known = {bank_key(account) for reading in readings for account in reading.sent_banks}
    numbers = {bank_key(reading.invoice.number) for reading in readings}
    lines = decoded(data).splitlines()
    if all(bank_key(x) in known | numbers for line in lines for x, _ in find_accounts([line])):
        return readings
    message = "The file has an account outside the column for bank details."
    found = reason("bank_unread", message, "bank_account")
    return [
        replace(reading, problems=(*reading.problems, found)) if reading.invoice.lines else reading
        for reading in readings
    ]


def _read_attached_csv(part: Part, carrier_id: str, column_map: ColumnMap | None) -> list[Reading]:
    readings = _read_csv(part.data, carrier_id, column_map)
    if any(item.code == "no_column_map" for item in readings[0].problems):
        message = "The attached CSV has a layout we do not know. Save it and send it by itself."
        return [not_read(carrier_id, message, part.lines)]
    if not any(reading.invoice.lines for reading in readings):
        # It may be a letter. By itself such a file is rejected, but here nobody would see it.
        return [not_read(carrier_id, "An attached text file has no invoice in it.", part.lines)]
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
