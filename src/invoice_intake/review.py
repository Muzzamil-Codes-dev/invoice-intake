"""What a person can do with something that stopped. Every change is one transaction."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from invoice_intake.checks import PRICE_TOLERANCE
from invoice_intake.correct import apply_corrections
from invoice_intake.csv_reader import ColumnMap, Unreadable, read_csv, read_header
from invoice_intake.intake import FileResult, judge, record
from invoice_intake.layout import DELIMITERS, ENCODINGS, suggest
from invoice_intake.model import (
    Decision,
    Invoice,
    Reading,
    Reason,
    SourceRow,
    amount_field,
    description_field,
    shipment_field,
)
from invoice_intake.readings import read
from invoice_intake.store import (
    Connection,
    SavedDecision,
    Store,
    StoredDocument,
    StoredFile,
    Suggestion,
    as_json,
)

LAYOUT_CODES = {"no_column_map", "carrier_unknown"}
BANK_CODES = {"bank_changed", "bank_unread"}
REQUIRED_COLUMNS = {
    "number",
    "issued_on",
    "currency",
    "shipment_ref",
    "amount",
    "subtotal",
    "tax",
    "total",
}
OPTIONAL_COLUMNS = {"description", "bank_account"}

Values = dict[str, str | None]


class Conflict(Exception):
    """Someone else got there first, or the document is not what the person saw."""


class BadInput(Exception):
    """The request makes no sense. The message is written for the person."""


@dataclass(frozen=True)
class EarlierInvoice:
    invoice_id: int
    values: Values
    line_count: int


@dataclass(frozen=True)
class Detail:
    document: StoredDocument
    values: Values
    line_count: int
    reasons: tuple[Reason, ...]
    duplicate: bool
    needs_layout: bool
    earlier: EarlierInvoice | None = None
    header: list[str] = field(default_factory=list)
    rows: tuple[SourceRow, ...] = ()
    sources: dict[str, tuple[int, int]] = field(default_factory=dict)
    decisions: list[SavedDecision] = field(default_factory=list)
    suggestion: Suggestion | None = None

    @property
    def outcome(self) -> str:
        return self.document.outcome


@dataclass(frozen=True)
class Checked:
    values: Values
    reasons: tuple[Reason, ...]
    duplicate: bool
    earlier: EarlierInvoice | None
    suggestion: Suggestion | None  # held back by these reasons, not by those on opening


@dataclass(frozen=True)
class Result:
    saved: bool
    reasons: tuple[Reason, ...] = ()  # what still stops it, when it was not saved
    earlier: EarlierInvoice | None = None
    suggestion: Suggestion | None = None


@dataclass(frozen=True)
class Layout:
    attempt: int
    carrier_id: str
    has_layout: bool
    header: list[str]
    sample_rows: list[list[str]]
    map: ColumnMap
    unsure: tuple[str, ...]


def field_values(invoice: Invoice) -> Values:
    """Every field by the name that reasons and corrections use."""

    def text(value: object) -> str | None:
        return None if value is None else str(value)

    values = {
        "number": invoice.number,
        "issued_on": text(invoice.issued_on),
        "currency": invoice.currency,
        "subtotal": text(invoice.subtotal),
        "tax": text(invoice.tax),
        "total": text(invoice.total),
        "bank_account": invoice.bank_account,
    }
    for number, line in enumerate(invoice.lines, start=1):
        values[shipment_field(number)] = line.shipment_ref
        values[description_field(number)] = line.description
        values[amount_field(number)] = text(line.amount)
    return values


# Looking


def waiting_list(
    conn: Connection, today: date, tolerance: Decimal = PRICE_TOLERANCE
) -> list[tuple[StoredDocument, bool]]:
    """Everything that waits, oldest first, and whether opening it now shows a suggestion."""
    with conn.transaction():
        store = Store(conn)
        documents = store.waiting()
        suggestions = store.newest_suggestions([document.id for document in documents])
        files: dict[int, list[Reading]] = {}  # each is read once, however many invoices it has

        def is_shown(document: StoredDocument) -> bool:
            suggestion = suggestions.get(document.id)
            if suggestion is None:
                return False
            if may_show(suggestion.action, None):  # so there is no need to read the file
                return True
            if document.file_id not in files:
                files[document.file_id] = _read_file(store, store.file(document.file_id))
            # waiting() only gives the latest attempt, so unlike _read_same this need not check it.
            reading = _same_reading(document, files[document.file_id])
            if reading is None:
                return False
            reasons = _judge(store, document, reading, today, tolerance).reasons
            return may_show(suggestion.action, reasons)

        return [(document, is_shown(document)) for document in documents]


def may_show(action: str, reasons: Iterable[Reason] | None) -> bool:
    """Whether a suggestion may be shown beside these reasons.

    Bank details, and what has to be corrected, always start with a person, so an accept is held
    back then. `reasons` is None when the original does not read the same, or was not read.
    """
    if action == "reject":
        return True
    return reasons is not None and all(
        item.may_accept and item.code not in BANK_CODES for item in reasons
    )


def _suggestion(
    store: Store, document_id: int, reasons: Iterable[Reason] | None
) -> Suggestion | None:
    """The newest one, if it may be shown. An older one never takes its place."""
    newest = store.newest_suggestions([document_id]).get(document_id)
    return newest if newest and may_show(newest.action, reasons) else None


def look(
    conn: Connection, document_id: int, today: date, tolerance: Decimal = PRICE_TOLERANCE
) -> Detail:
    with conn.transaction():
        store = Store(conn)
        document = store.document(document_id)
        reading = _read_same(store, document)
        decisions = store.decisions(document_id)
        header: list[str] = []
        if reading and reading.rows and document.file_kind == "csv":
            file = store.file(document.file_id)
            assert file.column_map is not None  # there are rows, so a map was used
            header = read_header(file.content, file.column_map)

        if document.waiting and reading:
            decision = _judge(store, document, reading, today, tolerance)
            reasons, duplicate = decision.reasons, decision.outcome == "duplicate"
            values = field_values(reading.invoice)
        else:
            reasons, duplicate = document.reasons, False
            values = field_values(document.was_read)
            for saved in decisions:
                values |= {
                    change["field"]: change["to"]
                    for change in saved.changes
                    if change["field"] in values
                }

        return Detail(
            document=document,
            values=values,
            line_count=len(document.was_read.lines),
            reasons=reasons,
            duplicate=duplicate,
            needs_layout=document.waiting and _stopped_by_layout(document),
            earlier=(
                _earlier(store, document.carrier_id, document.was_read.number)
                if document.waiting
                else None
            ),
            header=header,
            rows=reading.rows if reading else (),
            sources=reading.sources if reading else {},
            decisions=decisions,
            suggestion=(
                _suggestion(store, document_id, reasons if reading else None)
                if document.waiting
                else None
            ),
        )


def check_corrections(
    conn: Connection,
    document_id: int,
    corrections: dict[str, str],
    today: date,
    tolerance: Decimal = PRICE_TOLERANCE,
) -> Checked:
    with conn.transaction():
        store = Store(conn)
        document = store.document(document_id)
        corrected, decision = _correct(store, document, corrections, today, tolerance)
        return Checked(
            values=field_values(corrected.invoice),
            reasons=decision.reasons,
            duplicate=decision.outcome == "duplicate",
            earlier=_earlier(store, document.carrier_id, corrected.invoice.number),
            suggestion=_suggestion(store, document_id, decision.reasons),
        )


def _read_same(store: Store, document: StoredDocument) -> Reading | None:
    """Read the original again. None if that no longer gives what it gave on arrival."""
    file = store.file(document.file_id)
    if file.attempt != document.attempt:
        return None
    return _same_reading(document, _read_file(store, file))


def _read_file(store: Store, file: StoredFile) -> list[Reading]:
    known = store.reference_for(file.carrier_id, []).carrier_known
    return read(file, known)


def _same_reading(document: StoredDocument, readings: list[Reading]) -> Reading | None:
    if document.position > len(readings):
        return None
    reading = readings[document.position - 1]
    return reading if as_json(reading.invoice) == as_json(document.was_read) else None


def _correct(
    store: Store,
    document: StoredDocument,
    corrections: dict[str, str],
    today: date,
    tolerance: Decimal,
) -> tuple[Reading, Decision]:
    if not document.waiting:
        raise Conflict("This one has already been decided.")
    reading = _read_same(store, document)
    if reading is None:
        raise Conflict(
            "The app now reads this file differently than when it arrived. "
            "Reject this one and send the file again."
        )
    try:
        corrected = apply_corrections(reading, corrections)
    except ValueError as error:
        raise BadInput(str(error)) from error
    return corrected, _judge(store, document, corrected, today, tolerance)


def _judge(
    store: Store, document: StoredDocument, reading: Reading, today: date, tolerance: Decimal
) -> Decision:
    where = (document.file_id, document.position, document.carrier_id)
    return judge(store, reading, *where, today, tolerance)


def _earlier(store: Store, carrier_id: str, number: str | None) -> EarlierInvoice | None:
    earlier = store.find_invoice(carrier_id, number) if number else None
    if earlier is None:
        return None
    invoice = earlier.invoice
    return EarlierInvoice(earlier.invoice_id, field_values(invoice), len(invoice.lines))


# Deciding


def load_reviewed(
    conn: Connection,
    document_id: int,
    corrections: dict[str, str],
    accepted: Iterable[dict[str, str]],
    note: str,
    today: date,
    tolerance: Decimal = PRICE_TOLERANCE,
) -> Result:
    """Load a corrected invoice, if the person accepted exactly the reasons that remain."""
    accepted_reasons = {
        (item["code"], item.get("field") or None, item["message"]) for item in accepted
    }
    if accepted_reasons and not note.strip():
        raise BadInput("Please add a note saying why you accept this.")

    with conn.transaction():
        store = Store(conn)
        document = _lock(store, document_id)
        corrected, decision = _correct(store, document, corrections, today, tolerance)

        if decision.outcome == "duplicate":
            store.finish_document(document_id, "duplicate", duplicate_of=decision.duplicate_of)
        else:
            remaining = {(item.code, item.field, item.message) for item in decision.reasons}
            all_acceptable = all(item.may_accept for item in decision.reasons)
            if not all_acceptable or accepted_reasons != remaining:
                shown = _earlier(store, document.carrier_id, corrected.invoice.number)
                suggestion = _suggestion(store, document_id, decision.reasons)
                return Result(False, decision.reasons, shown, suggestion)
            earlier = store.find_invoice(document.carrier_id, corrected.invoice.number or "")
            invoice_id = store.save_invoice(
                corrected.invoice, replaces=earlier.invoice_id if earlier else None
            )
            store.finish_document(document_id, "loaded", invoice_id=invoice_id)

        before, after = field_values(document.was_read), field_values(corrected.invoice)
        changes = [
            {"field": name, "from": before[name], "to": after[name]}
            for name in before
            if before[name] != after[name]
        ]
        outcome = "duplicate" if decision.outcome == "duplicate" else "loaded"
        store.save_decision(document_id, outcome, changes, decision.reasons, note.strip())
        return Result(True)


def reject(conn: Connection, document_id: int, note: str) -> None:
    if not note.strip():
        raise BadInput("Please add a note saying why you reject this.")
    with conn.transaction():
        store = Store(conn)
        document = _lock(store, document_id)
        if not document.waiting:
            raise Conflict("This one has already been decided.")
        store.finish_document(document_id, "rejected")
        store.save_decision(document_id, "rejected", [], (), note.strip())


def _lock(store: Store, document_id: int) -> StoredDocument:
    """The carrier first, then the document, in the same order everywhere."""
    store.lock_carrier(store.document(document_id).carrier_id)
    store.lock_document(document_id)
    return store.document(document_id)


# Layouts


def suggest_layout(
    conn: Connection, file_id: int, delimiter: str | None = None, encoding: str | None = None
) -> Layout:
    if delimiter not in (None, *DELIMITERS) or encoding not in (None, *ENCODINGS):
        raise BadInput("We do not know that way of writing a CSV.")
    store = Store(conn)
    file = store.file(file_id)
    try:
        suggestion = suggest(file.content, delimiter, encoding)
    except Unreadable as error:
        raise BadInput(error.message) from error
    return Layout(
        attempt=file.attempt,
        carrier_id=file.carrier_id,
        has_layout=store.column_map(file.carrier_id) is not None,
        header=suggestion.header,
        sample_rows=suggestion.sample_rows,
        map=suggestion.map,
        unsure=suggestion.unsure,
    )


def preview_layout(
    conn: Connection, file_id: int, column_map: ColumnMap
) -> tuple[int, list[Reading]]:
    """How many invoices this map finds, and the first three. Saves nothing."""
    file = Store(conn).file(file_id)
    readings = _read_with(file.content, file.carrier_id, column_map)
    return len(readings), readings[:3]


def read_again(
    conn: Connection,
    file_id: int,
    attempt: int,
    carrier_id: str,
    column_map: ColumnMap | None,
    today: date,
    tolerance: Decimal = PRICE_TOLERANCE,
    replaces: str | None = None,
    no_bank_details: bool = False,
) -> FileResult:
    """Read a file that did not fit its layout once more, as the carrier it came from.

    A new layout is used for every later file, so `replaces` names the one the person saw, and
    `no_bank_details` is their yes to a layout that leaves the bank check out.
    """
    with conn.transaction():
        store = Store(conn)
        if not store.lock_carrier(carrier_id):
            raise BadInput("Please choose a carrier we know.")
        [document_id, *others] = store.document_ids(file_id)
        store.lock_document(document_id)
        document, file = store.document(document_id), store.file(file_id)
        if others or not document.waiting or not _stopped_by_layout(document):
            raise Conflict("This file has already been read.")
        if file.attempt != attempt:
            raise Conflict("Someone has read this file again since you opened it.")

        if column_map:
            _read_with(file.content, carrier_id, column_map)  # refuses a map that cannot work
            if "bank_account" not in column_map.columns and not no_bank_details:
                raise BadInput("Please confirm that this file has no bank details.")
            if store.layout_id(carrier_id) != replaces:
                raise Conflict("Someone changed this carrier's layout since you opened this.")
            store.save_column_map(carrier_id, column_map)
        used_map = store.column_map(carrier_id)
        changes = (
            []
            if carrier_id == file.carrier_id
            else [{"field": "carrier", "from": file.carrier_id, "to": carrier_id}]
        )
        store.save_decision(document_id, "read_again", changes, (), "")
        store.start_attempt(file_id, carrier_id, used_map)
        return record(store, file_id, today, tolerance)


def _stopped_by_layout(document: StoredDocument) -> bool:
    """A layout is only about the columns of a CSV."""
    return document.file_kind == "csv" and any(
        item.code in LAYOUT_CODES for item in document.reasons
    )


def _read_with(data: bytes, carrier_id: str, column_map: ColumnMap) -> list[Reading]:
    if column_map.delimiter not in DELIMITERS or column_map.encoding not in ENCODINGS:
        raise BadInput("We do not know that way of writing a CSV.")
    fields = set(column_map.columns)
    if fields - REQUIRED_COLUMNS - OPTIONAL_COLUMNS:
        raise BadInput("The layout names a field we do not have.")
    if REQUIRED_COLUMNS - fields:
        raise BadInput("Every needed field must have a column.")
    columns = [name.casefold() for name in column_map.columns.values()]
    if len(set(columns)) != len(columns):
        raise BadInput("One column is used for two fields.")
    try:
        readings = read_csv(data, carrier_id, column_map)
    except Unreadable as error:
        raise BadInput(error.message) from error
    first = readings[0]
    if not first.rows:  # the columns named are not in this file
        raise BadInput(first.problems[0].message)
    return readings
