"""The only module that talks to Postgres."""

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from decimal import Decimal
from importlib.resources import files
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb

from invoice_intake.checks import Reference, Shipment, shipment_key
from invoice_intake.csv_reader import ColumnMap
from invoice_intake.decide import Earlier
from invoice_intake.model import Decision, Invoice, Line, Reading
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
        rows = self.conn.execute(
            """SELECT ref, carrier_id, agreed_price, currency,
                      (SELECT min(invoices.id)
                       FROM invoice_lines JOIN invoices ON invoices.id = invoice_id
                       WHERE shipment_key = ref AND replaced_by IS NULL
                         AND invoices.id IS DISTINCT FROM %s)
               FROM shipments WHERE ref = ANY(%s)""",
            (ignoring, [shipment_key(ref) for ref in shipment_refs]),
        )
        return Reference(
            carrier_bank=carrier[0] if carrier else None,
            carrier_known=carrier is not None,
            shipments={row[0]: Shipment(*row) for row in rows},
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

    def file(self, file_id: int) -> StoredFile:
        row = self.conn.execute(
            """SELECT id, name, carrier_id, column_map, attempt, content
               FROM files JOIN originals USING (fingerprint) WHERE id = %s""",
            (file_id,),
        ).fetchone()
        if row is None:
            raise LookupError("There is no such file.")
        column_map = ColumnMap(**row[3]) if row[3] else None
        return StoredFile(row[0], row[1], row[2], column_map, row[4], row[5])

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
        self, data: bytes, name: str, carrier_id: str, column_map: ColumnMap | None
    ) -> int:
        name = name.encode("utf-8", "replace").decode()  # file names need not be real text
        fingerprint = hashlib.sha256(data).hexdigest()
        self.conn.execute(
            "INSERT INTO originals VALUES (%s, %s) ON CONFLICT DO NOTHING", (fingerprint, data)
        )
        return self._one_number(
            """INSERT INTO files (name, carrier_id, fingerprint, column_map)
               VALUES (%s, %s, %s, %s) RETURNING id""",
            (name, carrier_id, fingerprint, _map_json(column_map)),
        )

    def save_invoice(self, invoice: Invoice) -> int:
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
        return invoice_id

    def save_document(
        self, file_id: int, position: int, reading: Reading, decision: Decision
    ) -> None:
        """Record what happened to one document, and load its invoice if it passed."""
        loaded = decision.outcome == "loaded"
        invoice_id = self.save_invoice(reading.invoice) if loaded else None
        self.conn.execute(
            """INSERT INTO documents (file_id, position, outcome, reasons, was_read,
                                      invoice_id, duplicate_of)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (
                file_id,
                position,
                decision.outcome,
                Jsonb([asdict(reason) for reason in decision.reasons]),
                Jsonb(asdict(reading.invoice), dumps=_dump_exactly),
                invoice_id,
                decision.duplicate_of,
            ),
        )

    def _one_number(self, query: Any, values: tuple[Any, ...]) -> int:
        row = self.conn.execute(query, values).fetchone()
        assert row is not None  # every query sent here gives exactly one row
        return int(row[0])


def _map_json(column_map: ColumnMap | None) -> Jsonb | None:
    return Jsonb(asdict(column_map)) if column_map else None


def _dump_exactly(value: Any) -> str:
    """Amounts and dates become text, because a JSON number could lose cents."""
    return json.dumps(value, default=str)
