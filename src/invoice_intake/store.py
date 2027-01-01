"""The only module that talks to Postgres."""

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from importlib.resources import files
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb

from invoice_intake.answer import Answer, SavedAnswer
from invoice_intake.checks import Reference, Shipment, shipment_key
from invoice_intake.csv_reader import ColumnMap
from invoice_intake.decide import Earlier
from invoice_intake.document_text import Kind
from invoice_intake.model import Decision, Invoice, Line, Reading, Reason
from invoice_intake.values import number_key

type Connection = psycopg.Connection[tuple[Any, ...]]


def connect(url: str) -> Connection:
    # Autocommit, so the only transactions are the ones opened on purpose.
    return psycopg.connect(url, autocommit=True)


def create_database(url: str) -> None:
    """Make the database named in the URL, if it is not there yet."""
    name = conninfo_to_dict(url).get("dbname")
    if not name:
        raise ValueError("The Postgres URL has no database name at the end.")
    with connect(make_conninfo(url, dbname="postgres")) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(str(name))))


def migrate(conn: Connection, up_to: str | None = None) -> None:
    """Run each numbered SQL file once, in order."""
    scripts = sorted(
        (item for item in files("invoice_intake").joinpath("migrations").iterdir()),
        key=lambda item: item.name,
    )
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(1)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        done = {name for (name,) in conn.execute("SELECT name FROM schema_migrations")}
        for script in scripts:
            wanted = script.name.endswith(".sql") and (up_to is None or script.name <= up_to)
            if wanted and script.name not in done:
                conn.execute(script.read_bytes())
                conn.execute("INSERT INTO schema_migrations VALUES (%s)", (script.name,))


@dataclass(frozen=True)
class StoredFile:
    id: int
    name: str
    carrier_id: str
    column_map: ColumnMap | None  # the one it was read with
    attempt: int
    content: bytes
    kind: Kind
    answers: list[SavedAnswer | None]  # one for each part, for a PDF or an email


@dataclass(frozen=True)
class StoredDocument:
    id: int
    file_id: int
    file_name: str
    received_at: datetime
    attempt: int
    position: int
    outcome: str
    carrier_id: str
    carrier_name: str | None
    reasons: tuple[Reason, ...]  # the ones it had on arrival
    was_read: Invoice
    waiting: bool
    file_kind: Kind


@dataclass(frozen=True)
class SavedDecision:
    action: str
    changes: list[dict[str, Any]]
    accepted: list[dict[str, Any]]
    note: str
    decided_at: datetime


@dataclass(frozen=True)
class Suggestion:
    """What an assistant suggested. Its text can come from anyone, so it is only ever shown."""

    action: str
    why: str
    by: str  # the person who asked the assistant
    at: datetime


LAYOUT_ID = "md5(concat_ws('|', columns, date_order, decimal_mark, delimiter, encoding))"

DOCUMENTS = """
    SELECT documents.id, file_id, files.name, received_at, documents.attempt, position, outcome,
           files.carrier_id, carriers.name, reasons, was_read,
           outcome = 'needs_person' AND documents.attempt = files.attempt, files.kind
    FROM documents JOIN files ON files.id = file_id
         LEFT JOIN carriers ON carriers.id = files.carrier_id
"""


class Store:
    def __init__(self, conn: Connection) -> None:
        self.conn = conn

    # What Northgate knows before an invoice arrives

    def save_carrier(
        self, carrier_id: str, name: str, bank_account: str | None, column_map: ColumnMap | None
    ) -> None:
        self.conn.execute(
            """INSERT INTO carriers VALUES (%s, %s, %s)
               ON CONFLICT (id) DO UPDATE
               SET name = excluded.name, bank_account = excluded.bank_account""",
            (carrier_id, name, bank_account),
        )
        self.conn.execute("DELETE FROM column_maps WHERE carrier_id = %s", (carrier_id,))
        if column_map:
            self.save_column_map(carrier_id, column_map)

    def save_column_map(self, carrier_id: str, column_map: ColumnMap) -> None:
        self.conn.execute("DELETE FROM column_maps WHERE carrier_id = %s", (carrier_id,))
        self.conn.execute(
            "INSERT INTO column_maps VALUES (%s, %s, %s, %s, %s, %s)",
            (
                carrier_id,
                Jsonb(column_map.columns),
                column_map.date_order,
                column_map.decimal_mark,
                column_map.delimiter,
                column_map.encoding,
            ),
        )

    def save_shipment(self, ref: str, carrier_id: str, price: Decimal, currency: str) -> None:
        self.conn.execute(
            """INSERT INTO shipments VALUES (%s, %s, %s, %s)
               ON CONFLICT (ref) DO UPDATE
               SET carrier_id = excluded.carrier_id, agreed_price = excluded.agreed_price,
                   currency = excluded.currency""",
            (shipment_key(ref), carrier_id, price, currency),
        )

    # Reading

    def lock_carrier(self, carrier_id: str) -> bool:
        """Make other files from this carrier wait until this transaction ends."""
        found = self.conn.execute(
            "SELECT 1 FROM carriers WHERE id = %s FOR UPDATE", (carrier_id,)
        ).fetchone()
        return found is not None

    def column_map(self, carrier_id: str) -> ColumnMap | None:
        row = self.conn.execute(
            """SELECT columns, date_order, decimal_mark, delimiter, encoding
               FROM column_maps WHERE carrier_id = %s""",
            (carrier_id,),
        ).fetchone()
        return ColumnMap(*row) if row else None

    def reference_for(
        self, carrier_id: str, shipment_refs: Iterable[str], ignoring: int | None = None
    ) -> Reference:
        """What the checks compare an invoice with.

        `ignoring` is an earlier copy of the same invoice. Its shipments are not billed twice.
        """
        carrier = self.conn.execute(
            "SELECT bank_account FROM carriers WHERE id = %s", (carrier_id,)
        ).fetchone()
        keys = [shipment_key(ref) for ref in shipment_refs]
        rows = self.conn.execute(
            "SELECT ref, carrier_id, agreed_price, currency FROM shipments WHERE ref = ANY(%s)",
            (keys,),
        )
        # Asked of the invoices, not the shipments, because an unknown shipment can be accepted.
        billed = self.conn.execute(
            """SELECT DISTINCT shipment_key
               FROM invoice_lines JOIN invoices ON invoices.id = invoice_id
               WHERE shipment_key = ANY(%s) AND replaced_by IS NULL
                 AND invoices.id IS DISTINCT FROM %s""",
            (keys, ignoring),
        )
        return Reference(
            carrier_bank=carrier[0] if carrier else None,
            carrier_known=carrier is not None,
            shipments={row[0]: Shipment(*row) for row in rows},
            billed=frozenset(key for (key,) in billed),
        )

    def find_invoice(self, carrier_id: str, number: str) -> Earlier | None:
        """The active invoice with this number, if one is loaded."""
        row = self.conn.execute(
            """SELECT id FROM invoices
               WHERE carrier_id = %s AND number_key = %s AND replaced_by IS NULL""",
            (carrier_id, number_key(number)),
        ).fetchone()
        return Earlier(row[0], self.invoice(row[0])) if row else None

    def invoice(self, invoice_id: int) -> Invoice:
        row = self.conn.execute(
            """SELECT carrier_id, number, issued_on, currency, subtotal, tax, total, bank_account
               FROM invoices WHERE id = %s""",
            (invoice_id,),
        ).fetchone()
        if row is None:
            raise LookupError(f"There is no invoice {invoice_id}.")
        lines = self.conn.execute(
            """SELECT shipment_ref, description, amount FROM invoice_lines
               WHERE invoice_id = %s ORDER BY position""",
            (invoice_id,),
        )
        carrier_id, number, issued_on, currency, subtotal, tax, total, bank_account = row
        return Invoice(
            carrier_id=carrier_id,
            number=number,
            issued_on=issued_on,
            currency=currency,
            lines=tuple(Line(*line) for line in lines),
            subtotal=subtotal,
            tax=tax,
            total=total,
            bank_account=bank_account,
        )

    def loaded_before(self, file_id: int, position: int, invoice: Invoice) -> int | None:
        """The invoice this very document became when the same file came in earlier."""
        row = self.conn.execute(
            """SELECT invoice_id
               FROM files AS this
                    JOIN files AS other USING (fingerprint, carrier_id)
                    JOIN documents ON documents.file_id = other.id
                                  AND documents.attempt = other.attempt
               WHERE this.id = %s AND other.id <> this.id AND position = %s
                 AND outcome = 'loaded' AND was_read = %s
               ORDER BY invoice_id DESC LIMIT 1""",
            (file_id, position, Jsonb(as_json(invoice))),
        ).fetchone()
        return row[0] if row else None

    def layout_id(self, carrier_id: str) -> str | None:
        """Changes whenever the carrier's saved layout does."""
        row = self.conn.execute(
            f"SELECT {LAYOUT_ID} FROM column_maps WHERE carrier_id = %s", (carrier_id,)
        ).fetchone()
        return row[0] if row else None

    def carriers(self) -> list[tuple[str, str, str | None]]:
        """Id, name, and the id of the saved layout if there is one."""
        rows = self.conn.execute(
            f"""SELECT id, name, CASE WHEN column_maps.carrier_id IS NOT NULL THEN {LAYOUT_ID} END
               FROM carriers LEFT JOIN column_maps ON column_maps.carrier_id = id
               ORDER BY name"""
        )
        return [(row[0], row[1], row[2]) for row in rows]

    def document(self, document_id: int) -> StoredDocument:
        row = self.conn.execute(DOCUMENTS + " WHERE documents.id = %s", (document_id,)).fetchone()
        if row is None:
            raise LookupError("There is no such document.")
        return _document(row)

    def waiting(self) -> list[StoredDocument]:
        """Everything that needs a person, oldest first."""
        rows = self.conn.execute(
            DOCUMENTS
            + """ WHERE outcome = 'needs_person' AND documents.attempt = files.attempt
                  ORDER BY received_at, documents.id"""
        )
        return [_document(row) for row in rows]

    def document_ids(self, file_id: int) -> list[int]:
        """The documents of a file's latest attempt, in file order."""
        rows = self.conn.execute(
            "SELECT id FROM current_documents WHERE file_id = %s ORDER BY position", (file_id,)
        )
        ids = [row[0] for row in rows]
        if not ids:
            raise LookupError("There is no such file.")
        return ids

    def lock_document(self, document_id: int) -> None:
        """Two people wait for each other here. "No key" because a new suggestion points at the
        document, and one that is not finished would otherwise hold up everybody."""
        self.conn.execute("SELECT 1 FROM documents WHERE id = %s FOR NO KEY UPDATE", (document_id,))

    def decisions(self, document_id: int) -> list[SavedDecision]:
        rows = self.conn.execute(
            """SELECT action, changes, accepted, note, decided_at
               FROM decisions WHERE document_id = %s ORDER BY id""",
            (document_id,),
        )
        return [SavedDecision(*row) for row in rows]

    def newest_suggestions(self, document_ids: list[int]) -> dict[int, Suggestion]:
        """The last one for each document that has any, by document id.

        One whose reason nobody can read counts as none.
        """
        rows = self.conn.execute(
            """SELECT DISTINCT ON (document_id) document_id, action, why, person_name, suggested_at
               FROM assistant.suggestions WHERE document_id = ANY(%s)
               ORDER BY document_id, id DESC""",
            (document_ids,),
        )
        return {row[0]: Suggestion(*row[1:]) for row in rows if is_readable(row[2])}

    def outcomes_by_carrier(self) -> list[tuple[str, str | None, str, int]]:
        """Carrier id, name, outcome and count."""
        rows = self.conn.execute(
            """SELECT carrier_id, carriers.name, outcome, count(*)
               FROM current_documents LEFT JOIN carriers ON carriers.id = carrier_id
               GROUP BY 1, 2, 3 ORDER BY 2 NULLS LAST, 1, 3"""
        )
        return [(row[0], row[1], row[2], row[3]) for row in rows]

    def file(self, file_id: int) -> StoredFile:
        row = self.conn.execute(
            """SELECT id, name, carrier_id, column_map, attempt, content, kind, answers
               FROM files JOIN originals USING (fingerprint) WHERE id = %s""",
            (file_id,),
        ).fetchone()
        if row is None:
            raise LookupError("There is no such file.")
        column_map = ColumnMap(**row[3]) if row[3] else None
        answers = [_answer_from(saved) for saved in row[7]]
        return StoredFile(row[0], row[1], row[2], column_map, row[4], row[5], row[6], answers)

    def answers_before(self, data: bytes, kind: Kind) -> list[SavedAnswer | None]:
        """What was answered when the same file came in last, if every question had an answer."""
        row = self.conn.execute(
            """SELECT answers FROM files
               WHERE fingerprint = %s AND kind = %s ORDER BY id DESC LIMIT 1""",
            (_fingerprint(data), kind),
        ).fetchone()
        answers = [_answer_from(saved) for saved in row[0]] if row else []
        return [] if any(saved and saved.problem for saved in answers) else answers

    def invoice_from(self, file_id: int, position: int) -> Invoice | None:
        """The invoice one document became, if it was loaded."""
        row = self.conn.execute(
            """SELECT invoice_id FROM current_documents
               WHERE file_id = %s AND position = %s AND invoice_id IS NOT NULL""",
            (file_id, position),
        ).fetchone()
        return self.invoice(row[0]) if row else None

    def file_count(self) -> int:
        return self._one_number("SELECT count(*) FROM files", ())

    def outcome_counts(self) -> list[tuple[str, int]]:
        rows = self.conn.execute(
            """SELECT outcome, count(*) FROM current_documents
               GROUP BY outcome ORDER BY count(*) DESC, 1"""
        )
        return [(outcome, count) for outcome, count in rows]

    def reason_counts(self) -> list[tuple[str, int]]:
        rows = self.conn.execute(
            """SELECT reason ->> 'code', count(*)
               FROM current_documents, jsonb_array_elements(reasons) AS reason
               GROUP BY 1 ORDER BY count(*) DESC, 1"""
        )
        return [(code, count) for code, count in rows]

    # Writing

    def save_file(
        self,
        data: bytes,
        name: str,
        carrier_id: str,
        column_map: ColumnMap | None,
        kind: Kind = "csv",
        answers: list[SavedAnswer | None] | None = None,
    ) -> int:
        name = name.encode("utf-8", "replace").decode()  # file names need not be real text
        fingerprint = _fingerprint(data)
        self.conn.execute(
            "INSERT INTO originals VALUES (%s, %s) ON CONFLICT DO NOTHING", (fingerprint, data)
        )
        return self._one_number(
            """INSERT INTO files (name, carrier_id, fingerprint, column_map, kind, answers)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
            (
                name,
                carrier_id,
                fingerprint,
                _map_json(column_map),
                kind,
                Jsonb([_answer_json(saved) for saved in answers or []]),
            ),
        )

    def save_invoice(self, invoice: Invoice, replaces: int | None = None) -> int:
        if replaces is not None:
            # Only one invoice per number may be active, so the first steps aside before the
            # new one exists. It points at itself until there is an id to point at.
            self._replace(replaces, by=replaces)
        invoice_id = self._one_number(
            """INSERT INTO invoices (carrier_id, number, number_key, issued_on, currency,
                                     subtotal, tax, total, bank_account)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (
                invoice.carrier_id,
                invoice.number,
                number_key(invoice.number or ""),
                invoice.issued_on,
                invoice.currency,
                invoice.subtotal,
                invoice.tax,
                invoice.total,
                invoice.bank_account,
            ),
        )
        for position, line in enumerate(invoice.lines, start=1):
            key = shipment_key(line.shipment_ref or "")
            self.conn.execute(
                "INSERT INTO invoice_lines VALUES (%s, %s, %s, %s, %s, %s)",
                (invoice_id, position, line.shipment_ref, key, line.description, line.amount),
            )
        if replaces is not None:
            self._replace(replaces, by=invoice_id)
        return invoice_id

    def _replace(self, invoice_id: int, by: int) -> None:
        self.conn.execute("UPDATE invoices SET replaced_by = %s WHERE id = %s", (by, invoice_id))

    def save_document(
        self, file_id: int, position: int, reading: Reading, decision: Decision
    ) -> None:
        """Record what happened to one document, and load its invoice if it passed."""
        loaded = decision.outcome == "loaded"
        invoice_id = self.save_invoice(reading.invoice) if loaded else None
        self.conn.execute(
            """INSERT INTO documents (attempt, file_id, position, outcome, reasons, was_read,
                                      invoice_id, duplicate_of)
               VALUES ((SELECT attempt FROM files WHERE id = %s), %s, %s, %s, %s, %s, %s, %s)""",
            (
                file_id,
                file_id,
                position,
                decision.outcome,
                Jsonb([asdict(reason) for reason in decision.reasons]),
                Jsonb(as_json(reading.invoice)),
                invoice_id,
                decision.duplicate_of,
            ),
        )

    def finish_document(
        self,
        document_id: int,
        outcome: str,
        invoice_id: int | None = None,
        duplicate_of: int | None = None,
    ) -> None:
        self.conn.execute(
            "UPDATE documents SET outcome = %s, invoice_id = %s, duplicate_of = %s WHERE id = %s",
            (outcome, invoice_id, duplicate_of, document_id),
        )

    def save_decision(
        self,
        document_id: int,
        action: str,
        changes: list[dict[str, Any]],
        accepted: Iterable[Reason],
        note: str,
    ) -> None:
        self.conn.execute(
            """INSERT INTO decisions (document_id, action, changes, accepted, note)
               VALUES (%s, %s, %s, %s, %s)""",
            (
                document_id,
                action,
                Jsonb(changes),
                Jsonb([asdict(reason) for reason in accepted]),
                note,
            ),
        )

    def start_attempt(self, file_id: int, carrier_id: str, column_map: ColumnMap | None) -> None:
        self.conn.execute(
            """UPDATE files SET attempt = attempt + 1, carrier_id = %s, column_map = %s
               WHERE id = %s""",
            (carrier_id, _map_json(column_map), file_id),
        )

    def _one_number(self, query: Any, values: tuple[Any, ...]) -> int:
        row = self.conn.execute(query, values).fetchone()
        assert row is not None  # every query sent here gives exactly one row
        return int(row[0])


# Korean letters that only fill a space, so nothing is drawn.
EMPTY_LETTERS = "\u115f\u1160\u3164\uffa0"
# These turn the text after them around, so a person reads something else than what is there.
TURNS_TEXT = "\u202a\u202b\u202d\u202e\u2066\u2067\u2068"


def is_readable(text: str) -> bool:
    """Whether a person sees a letter or a number, in the order it was written. The server for
    the assistant asks this too."""
    if any(letter in TURNS_TEXT for letter in text):
        return False
    return any(letter.isalnum() and letter not in EMPTY_LETTERS for letter in text)


def _fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _answer_json(saved: SavedAnswer | None) -> dict[str, Any] | None:
    if saved is None:
        return None
    answer = saved.answer.model_dump() if saved.answer else None
    return {**vars(saved), "answer": answer}


def _answer_from(saved: dict[str, Any] | None) -> SavedAnswer | None:
    if saved is None:
        return None
    answer = Answer.model_validate(saved["answer"]) if saved["answer"] else None
    return SavedAnswer(**{**saved, "answer": answer})


def _map_json(column_map: ColumnMap | None) -> Jsonb | None:
    return Jsonb(asdict(column_map)) if column_map else None


def as_json(invoice: Invoice) -> dict[str, Any]:
    """Amounts and dates become text, because a JSON number could lose cents."""
    plain: dict[str, Any] = json.loads(json.dumps(asdict(invoice), default=str))
    return plain


def _from_json(value: dict[str, Any]) -> Invoice:
    def amount(text: str | None) -> Decimal | None:
        return None if text is None else Decimal(text)

    lines = tuple(
        Line(line["shipment_ref"], line["description"], amount(line["amount"]))
        for line in value["lines"]
    )
    return Invoice(
        carrier_id=value["carrier_id"],
        number=value["number"],
        issued_on=date.fromisoformat(value["issued_on"]) if value["issued_on"] else None,
        currency=value["currency"],
        lines=lines,
        subtotal=amount(value["subtotal"]),
        tax=amount(value["tax"]),
        total=amount(value["total"]),
        bank_account=value["bank_account"],
    )


def _document(row: tuple[Any, ...]) -> StoredDocument:
    values = list(row)
    values[9] = tuple(Reason(**reason) for reason in row[9])
    values[10] = _from_json(row[10])
    return StoredDocument(*values)
