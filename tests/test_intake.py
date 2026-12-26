import json
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from invoice_intake import cli
from invoice_intake.csv_reader import ColumnMap, read_csv
from invoice_intake.intake import load_file
from invoice_intake.model import Decision, Reading
from invoice_intake.store import Connection, Store, connect
from tests.conftest import TEST_URL

TODAY = date(2026, 6, 15)
COLUMNS = {
    "number": "No",
    "issued_on": "Date",
    "currency": "Cur",
    "shipment_ref": "Ship",
    "amount": "Amount",
    "subtotal": "Net",
    "tax": "Tax",
    "total": "Total",
}
COLUMN_MAP = ColumnMap(COLUMNS, "dmy", ".", ",", "utf-8")
HEADER = "No,Date,Cur,Ship,Amount,Net,Tax,Total\n"


def row(number: str, shipment: str, day: str = "01/06/2026", amount: str = "100.00") -> str:
    return f"{number},{day},EUR,{shipment},{amount},{amount},0.00,{amount}\n"


@pytest.fixture
def ready(conn: Connection) -> Connection:
    store = Store(conn)
    for carrier in ("acme", "other"):
        store.save_carrier(carrier, carrier.title(), None, COLUMN_MAP)
        for number in range(1, 6):
            ref = f"{carrier[0].upper()}{number}"
            store.save_shipment(ref, carrier, Decimal("100.00"), "EUR")
    return conn


def load(conn: Connection, text: str, carrier: str = "acme") -> list[Decision]:
    return load_file(conn, text.encode(), "test.csv", carrier, TODAY).documents


def outcomes(decisions: list[Decision]) -> list[str]:
    return [decision.outcome for decision in decisions]


def codes(decision: Decision) -> list[str]:
    return [reason.code for reason in decision.reasons]


def count(conn: Connection, table: str) -> int:
    result = conn.execute(f"SELECT count(*) FROM {table}".encode()).fetchone()
    assert result is not None
    return int(result[0])


def test_the_same_file_twice_gives_one_invoice(ready: Connection) -> None:
    text = HEADER + row("INV-1", "A1")
    assert outcomes(load(ready, text)) == ["loaded"]
    [second] = load(ready, text)
    assert second.outcome == "duplicate"
    assert second.duplicate_of is not None
    assert count(ready, "invoices") == 1
    assert count(ready, "files") == 2


def test_two_uploads_at_once_give_one_invoice(ready: Connection) -> None:
    text = HEADER + row("INV-1", "A1")
    start = threading.Barrier(2)
    results: list[str] = []

    def upload() -> None:
        with connect(TEST_URL) as own_connection:
            start.wait()
            results.extend(outcomes(load(own_connection, text)))

    threads = [threading.Thread(target=upload) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["duplicate", "loaded"]
    assert count(ready, "invoices") == 1


def test_a_second_file_waits_for_the_first_so_a_shipment_is_not_billed_twice(
    ready: Connection,
) -> None:
    results: list[Decision] = []

    def upload_another_file() -> None:
        with connect(TEST_URL) as own_connection:
            results.extend(load(own_connection, HEADER + row("INV-2", "A1")))

    second = threading.Thread(target=upload_another_file)
    with ready.transaction():  # the first upload, not finished yet
        store = Store(ready)
        store.lock_carrier("acme")
        [first] = read_csv((HEADER + row("INV-1", "A1")).encode(), "acme", COLUMN_MAP)
        store.save_invoice(first.invoice)
        second.start()
        second.join(timeout=0.5)
        assert results == []
    second.join()
    assert [codes(decision) for decision in results] == [["shipment_already_billed"]]


def test_two_invoices_for_one_shipment_load_only_the_first(ready: Connection) -> None:
    first, second = load(ready, HEADER + row("INV-1", "A1") + row("INV-2", "A1"))
    assert first.outcome == "loaded"
    assert (second.outcome, codes(second)) == ("needs_person", ["shipment_already_billed"])


def test_a_number_that_lost_its_zeros_still_stops(ready: Connection) -> None:
    first, second = load(ready, HEADER + row("000123", "A1") + row("123", "A1"))
    assert first.outcome == "loaded"
    assert codes(second) == ["shipment_already_billed"]


def test_the_same_number_with_other_content_gives_only_that_reason(ready: Connection) -> None:
    load(ready, HEADER + row("INV-1", "A1"))
    [changed] = load(ready, HEADER + row("INV-1", "A1", day="02/06/2026"))
    assert codes(changed) == ["same_number_different_content"]


def test_the_same_number_from_two_carriers_is_fine(ready: Connection) -> None:
    assert outcomes(load(ready, HEADER + row("INV-1", "A1"))) == ["loaded"]
    assert outcomes(load(ready, HEADER + row("INV-1", "O1"), "other")) == ["loaded"]


def test_a_carrier_one_day_ahead_of_us(ready: Connection) -> None:
    text = HEADER + row("INV-1", "A1", day="16/06/2026") + row("INV-2", "A2", day="17/06/2026")
    tomorrow, later = load(ready, text)
    assert tomorrow.outcome == "loaded"
    assert codes(later) == ["date_in_future"]


def test_a_crash_leaves_the_file_untouched_and_a_second_run_loads_it(
    ready: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = HEADER + row("INV-1", "A1") + row("INV-2", "A2") + row("INV-3", "A3")
    real_save = Store.save_document

    def crash_on_second(
        self: Store, file_id: int, position: int, reading: Reading, decision: Decision
    ) -> None:
        if position == 2:
            raise RuntimeError("power cut")
        real_save(self, file_id, position, reading, decision)

    with monkeypatch.context() as patched:
        patched.setattr(Store, "save_document", crash_on_second)
        with pytest.raises(RuntimeError):
            load(ready, text)
    for table in ("originals", "files", "documents", "invoices", "invoice_lines"):
        assert count(ready, table) == 0
    assert outcomes(load(ready, text)) == ["loaded"] * 3


def test_nothing_is_dropped_from_a_mixed_batch(ready: Connection) -> None:
    good = HEADER + row("INV-1", "A1")
    batch = [
        load(ready, good + row("INV-2", "A9") + row("", "A2")),
        load(ready, good),
        load(ready, ""),
        load(ready, "\0\0"),
        load(ready, "Wrong,Columns\n1,2\n"),
        load(ready, good, "nobody"),
    ]
    assert [outcomes(documents) for documents in batch] == [
        ["loaded", "needs_person", "needs_person"],
        ["duplicate"],
        ["rejected"],
        ["rejected"],
        ["needs_person"],
        ["needs_person"],
    ]
    assert codes(batch[4][0]) == ["no_column_map"]
    assert codes(batch[5][0]) == ["carrier_unknown"]
    assert count(ready, "documents") == 8
    assert count(ready, "files") == 6


def test_a_known_carrier_without_a_saved_map(ready: Connection) -> None:
    Store(ready).save_carrier("new", "New", None, None)
    [document] = load(ready, HEADER + row("INV-1", "A1"), "new")
    assert codes(document) == ["no_column_map"]


def test_loading_inside_an_open_transaction_is_refused(ready: Connection) -> None:
    with ready.transaction(), pytest.raises(RuntimeError, match="transaction"):
        load(ready, HEADER)


def test_the_command_line(
    ready: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("INVOICE_INTAKE_DATABASE_URL", TEST_URL)
    reference = {
        "carriers": [
            {
                "id": "demo",
                "name": "Demo",
                "bank_account": "NL01SECRET",
                "column_map": {
                    "columns": {**COLUMNS, "bank_account": "IBAN"},
                    "date_order": "dmy",
                    "decimal_mark": ".",
                    "delimiter": ",",
                    "encoding": "utf-8",
                },
            }
        ],
        "shipments": [
            {"ref": "D1", "carrier_id": "demo", "agreed_price": "100.00", "currency": "EUR"},
            {"ref": "D2", "carrier_id": "demo", "agreed_price": "100.00", "currency": "EUR"},
        ],
    }
    (tmp_path / "reference.json").write_text(json.dumps(reference))
    lines = [HEADER, row("INV-1", "D1", "01/06/2025"), row("INV-2", "D2", "01/06/2025")]
    header, good, bad = (line.strip() for line in lines)
    invoice = tmp_path / "invoices.csv"
    invoice.write_text(f"{header},IBAN\n{good},NL01 secret\n{bad},XX99OTHER\n")

    assert cli.main(["setup-demo", str(tmp_path / "reference.json")]) == 0
    assert cli.main(["load", "--carrier", "demo", str(invoice)]) == 0
    printed = capsys.readouterr().out
    assert "INV-1: loaded" in printed
    assert "INV-2: needs a person" in printed
    assert "SECRET" not in printed.upper() and "XX99" not in printed

    assert cli.main(["load", "--carrier", "demo", str(tmp_path / "no.csv"), str(invoice)]) == 1
    both = capsys.readouterr()
    assert "no.csv" in both.err
    assert "INV-1: duplicate" in both.out

    assert cli.main(["status"]) == 0
    printed_status = capsys.readouterr().out
    assert "Files: 2" in printed_status
    assert "bank_changed: 2" in printed_status


@pytest.fixture
def cli_ready(ready: Connection, monkeypatch: pytest.MonkeyPatch) -> Connection:
    monkeypatch.setenv("INVOICE_INTAKE_DATABASE_URL", TEST_URL)
    return ready


def write(folder: Path, name: str, text: str) -> str:
    (folder / name).write_text(text)
    return str(folder / name)


def test_the_command_line_uses_the_price_tolerance_and_todays_date(
    cli_ready: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("INVOICE_INTAKE_PRICE_TOLERANCE", "5")
    rows = row("INV-1", "A1", "01/06/2025", "104.00") + row("INV-2", "A2", "01/06/2099")
    assert cli.main(["load", "--carrier", "acme", write(tmp_path, "a.csv", HEADER + rows)]) == 0
    printed = capsys.readouterr().out
    assert "INV-1: loaded" in printed
    assert "is in the future" in printed


@pytest.mark.parametrize("value", ["0,50", "NaN", "Infinity", "-1"])
def test_a_price_tolerance_that_makes_no_sense_is_refused(
    cli_ready: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    monkeypatch.setenv("INVOICE_INTAKE_PRICE_TOLERANCE", value)
    file = write(tmp_path, "a.csv", HEADER + row("INV-1", "A1", "01/06/2025"))
    assert cli.main(["load", "--carrier", "acme", file]) == 1
    assert "INVOICE_INTAKE_PRICE_TOLERANCE" in capsys.readouterr().err
    assert count(cli_ready, "files") == 0


def test_a_database_error_in_one_file_does_not_stop_the_next(
    cli_ready: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    real_save = Store.save_file

    def fail_on_first(
        self: Store, data: bytes, name: str, carrier_id: str, column_map: ColumnMap | None
    ) -> int:
        if name == "a.csv":
            raise psycopg.errors.ProgramLimitExceeded("the contents of the file")
        return real_save(self, data, name, carrier_id, column_map)

    monkeypatch.setattr(Store, "save_file", fail_on_first)
    first = write(tmp_path, "a.csv", HEADER + row("INV-1", "A1", "01/06/2025"))
    second = write(tmp_path, "b.csv", HEADER + row("INV-2", "A2", "01/06/2025"))
    assert cli.main(["load", "--carrier", "acme", first, second]) == 1
    printed = capsys.readouterr()
    assert "a.csv" in printed.err and "contents" not in printed.err
    assert "INV-2: loaded" in printed.out


@pytest.mark.parametrize("url", ["postgresql://127.0.0.1:1/invoice_intake", "not a url"])
def test_no_database_gives_one_plain_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], url: str
) -> None:
    monkeypatch.setenv("INVOICE_INTAKE_DATABASE_URL", url)
    assert cli.main(["status"]) == 1
    assert "Postgres" in capsys.readouterr().err


def test_status_before_setup_says_what_to_run(
    cli_ready: Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    cli_ready.execute("DROP SCHEMA public CASCADE")
    cli_ready.execute("CREATE SCHEMA public")
    assert cli.main(["status"]) == 1
    assert "setup-demo" in capsys.readouterr().err


def test_setup_without_its_file_or_a_database_name(
    cli_ready: Connection, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["setup-demo", "nowhere.json"]) == 1
    assert "nowhere.json" in capsys.readouterr().err
    monkeypatch.setenv("INVOICE_INTAKE_DATABASE_URL", TEST_URL.rsplit("/", 1)[0])
    assert cli.main(["setup-demo", "evaluation/data/reference.json"]) == 1
    assert "database name" in capsys.readouterr().err


def test_text_from_a_file_cannot_control_the_terminal(
    cli_ready: Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = write(tmp_path, "a.csv", HEADER + row("INV-1", "A\x1b[2J", "01/06/2025"))
    assert cli.main(["load", "--carrier", "acme", file]) == 0
    assert "\x1b" not in capsys.readouterr().out
