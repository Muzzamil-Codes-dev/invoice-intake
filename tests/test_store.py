from datetime import date
from decimal import Decimal

import psycopg
import pytest

from evaluation.scratch_db import open_empty
from invoice_intake.csv_reader import ColumnMap
from invoice_intake.intake import load_file
from invoice_intake.model import Invoice, Line
from invoice_intake.store import Connection, Store, migrate

INVOICE = Invoice(
    carrier_id="acme",
    number="INV-001",
    issued_on=date(2026, 4, 3),
    currency="EUR",
    lines=(Line("s1", "Freight", Decimal("999999999999.98")), Line("S2", "", Decimal("0.01"))),
    subtotal=Decimal("999999999999.99"),
    tax=Decimal("0.00"),
    total=Decimal("999999999999.99"),
    bank_account="NL01",
)
COLUMN_MAP = ColumnMap({"number": "Inv No"}, None, ",", ";", "cp1252")


@pytest.fixture
def store(conn: Connection) -> Store:
    store = Store(conn)
    store.save_carrier("acme", "Acme", "NL01", COLUMN_MAP)
    store.save_carrier("other", "Other", None, None)
    store.save_shipment("S1", "acme", Decimal("10.10"), "EUR")
    return store


def test_migrating_twice_changes_nothing(conn: Connection) -> None:
    applied = conn.execute("SELECT * FROM schema_migrations").fetchall()
    migrate(conn)
    assert conn.execute("SELECT * FROM schema_migrations").fetchall() == applied


def test_amounts_and_lines_come_back_the_same(store: Store) -> None:
    invoice_id = store.save_invoice(INVOICE)
    earlier = store.find_invoice("acme", "inv 001")
    assert earlier is not None
    assert earlier.invoice_id == invoice_id
    assert earlier.invoice == INVOICE


def test_the_same_number_from_another_carrier_is_not_found(store: Store) -> None:
    store.save_invoice(INVOICE)
    assert store.find_invoice("other", "INV-001") is None


def test_only_one_active_invoice_per_number(store: Store, conn: Connection) -> None:
    first = store.save_invoice(INVOICE)
    with pytest.raises(psycopg.errors.UniqueViolation):
        store.save_invoice(INVOICE)
    # A replacement has to retire the first one before it can load.
    with conn.transaction():
        conn.execute("UPDATE invoices SET replaced_by = id WHERE id = %s", (first,))
        second = store.save_invoice(INVOICE)
        conn.execute("UPDATE invoices SET replaced_by = %s WHERE id = %s", (second, first))
    earlier = store.find_invoice("acme", "INV-001")
    assert earlier is not None and earlier.invoice_id == second
    assert store.reference_for("acme", ["S1"], ignoring=second).shipments["S1"].billed_by is None
    conn.execute("UPDATE invoices SET replaced_by = id WHERE id = %s", (second,))
    assert store.find_invoice("acme", "INV-001") is None


def test_reference_says_who_billed_a_shipment(store: Store) -> None:
    before = store.reference_for("acme", ["s1 ", "S9"])
    assert before.carrier_known and before.carrier_bank == "NL01"
    assert set(before.shipments) == {"S1"}
    assert before.shipments["S1"].agreed_price == Decimal("10.10")
    assert before.shipments["S1"].billed_by is None

    invoice_id = store.save_invoice(INVOICE)
    assert store.reference_for("acme", ["S1"]).shipments["S1"].billed_by == invoice_id
    own = store.reference_for("acme", ["S1"], ignoring=invoice_id)
    assert own.shipments["S1"].billed_by is None


def test_an_unknown_carrier(store: Store) -> None:
    assert not store.lock_carrier("nobody")
    assert not store.reference_for("nobody", []).carrier_known
    assert store.column_map("nobody") is None


def test_column_map_comes_back_the_same(store: Store) -> None:
    assert store.lock_carrier("acme")
    assert store.column_map("acme") == COLUMN_MAP
    assert store.column_map("other") is None


def test_an_original_is_kept_once_and_each_arrival_is_recorded(
    store: Store, conn: Connection
) -> None:
    assert store.save_file(b"\x00\xff", "a.csv", "acme", None) != store.save_file(
        b"\x00\xff", "b.csv", "nobody", None
    )
    assert conn.execute("SELECT content FROM originals").fetchall() == [(b"\x00\xff",)]


def test_the_wiping_helper_refuses_any_other_database() -> None:
    with pytest.raises(ValueError, match="only accepts invoice_intake_test"):
        open_empty("postgresql://localhost/invoice_intake", "invoice_intake_test")


def test_a_file_name_that_is_not_real_text_is_still_recorded(store: Store) -> None:
    assert store.save_file(b"x", "\udcff.csv", "acme", None) > 0


def test_a_database_from_plan_1_keeps_its_rows(conn: Connection) -> None:
    conn.execute("DROP SCHEMA public CASCADE")
    conn.execute("CREATE SCHEMA public")
    migrate(conn, up_to="001_start.sql")
    store = Store(conn)
    store.save_carrier("acme", "Acme", None, COLUMN_MAP)
    conn.execute("INSERT INTO originals VALUES ('f', 'x')")
    conn.execute(
        "INSERT INTO files (name, carrier_id, fingerprint) "
        " VALUES ('a', 'acme', 'f'), ('b', '?', 'f')"
    )
    conn.execute(
        """INSERT INTO documents (file_id, position, outcome, reasons, was_read)
           VALUES (1, 1, 'rejected', '[]', '{}'), (2, 1, 'needs_person', '[]', '{}')"""
    )
    migrate(conn)
    assert store.outcome_counts() == [("needs_person", 1), ("rejected", 1)]
    assert store.file(1).column_map == COLUMN_MAP
    assert store.file(2).column_map is None


def test_a_file_remembers_the_map_it_was_read_with(store: Store, conn: Connection) -> None:
    file_id = load_file(conn, b"nothing", "a.csv", "acme", date(2026, 6, 15)).file_id
    store.save_carrier("acme", "Acme", None, ColumnMap({}, None, ".", ",", "utf-8"))
    file = store.file(file_id)
    assert file.column_map == COLUMN_MAP
    assert (file.name, file.carrier_id, file.attempt, file.content) == (
        "a.csv", "acme", 1, b"nothing",
    )  # fmt: skip
