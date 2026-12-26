import threading
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from invoice_intake.csv_reader import ColumnMap
from invoice_intake.intake import load_file
from invoice_intake.review import (
    BadInput,
    Conflict,
    check_corrections,
    load_reviewed,
    look,
    preview_layout,
    read_again,
    reject,
    suggest_layout,
)
from invoice_intake.store import Connection, Store, connect
from tests.conftest import TEST_URL
from tests.test_intake import COLUMN_MAP, COLUMNS, HEADER, count, row

TODAY = date(2026, 6, 15)
WITH_BANK = ColumnMap({**COLUMNS, "bank_account": "IBAN"}, "dmy", ".", ",", "utf-8")


@pytest.fixture
def ready(conn: Connection) -> Connection:
    store = Store(conn)
    store.save_carrier("acme", "Acme", "NL01", COLUMN_MAP)
    store.save_carrier("banker", "Banker", "NL01", WITH_BANK)
    store.save_carrier("new", "New", None, None)
    for number in range(1, 6):
        store.save_shipment(f"A{number}", "acme", Decimal("100.00"), "EUR")
        store.save_shipment(f"B{number}", "banker", Decimal("100.00"), "EUR")
        store.save_shipment(f"N{number}", "new", Decimal("100.00"), "EUR")
    return conn


def send(conn: Connection, text: str, carrier: str = "acme") -> list[int]:
    """Load a file and return its document ids."""
    file_id = load_file(conn, (HEADER + text).encode(), "a.csv", carrier, TODAY).file_id
    return Store(conn).document_ids(file_id)


def seen(conn: Connection, document_id: int, corrections: dict[str, str]) -> list[dict[str, str]]:
    """What the page sends back when someone accepts every reason on screen."""
    checked = check_corrections(conn, document_id, corrections, TODAY)
    return [
        {"code": item.code, "field": item.field or "", "message": item.message}
        for item in checked.reasons
    ]


def codes(conn: Connection, document_id: int) -> list[str]:
    return [item.code for item in look(conn, document_id, TODAY).reasons]


def test_looking_shows_values_and_where_they_came_from(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    detail = look(ready, document_id, TODAY)
    assert detail.outcome == "needs_person"
    assert detail.values["total"] == "120.00"
    assert detail.values["issued_on"] == "2026-06-01"
    assert detail.values["bank_account"] is None
    assert detail.values["line 1 shipment"] == "A1"
    assert detail.header[0] == "No"
    assert detail.rows[0].cells[0] == "INV-1"
    assert detail.sources["total"] == (2, 8)
    assert [item.code for item in detail.reasons] == ["price_differs"]
    assert not detail.needs_layout


def test_accepting_exactly_what_is_shown_loads_it(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    result = load_reviewed(ready, document_id, {}, seen(ready, document_id, {}), "By phone", TODAY)
    assert result.saved
    detail = look(ready, document_id, TODAY)
    assert detail.outcome == "loaded"
    assert detail.decisions[0].note == "By phone"
    assert [item["code"] for item in detail.decisions[0].accepted] == ["price_differs"]


def test_one_reason_too_few_loads_nothing(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", "20/06/2026", "120.00"))
    accepted = seen(ready, document_id, {})
    assert len(accepted) == 2
    result = load_reviewed(ready, document_id, {}, accepted[:1], "ok", TODAY)
    assert not result.saved
    assert {item.code for item in result.reasons} == {"date_in_future", "price_differs"}
    assert count(ready, "invoices") == count(ready, "decisions") == 0


def test_a_sum_that_is_wrong_can_never_be_accepted(ready: Connection) -> None:
    [document_id] = send(ready, "INV-1,01/06/2026,EUR,A1,100.00,100.00,0.00,130.00\n")
    result = load_reviewed(ready, document_id, {}, seen(ready, document_id, {}), "ok", TODAY)
    assert not result.saved
    assert count(ready, "invoices") == 0


def test_accepting_needs_a_note(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    with pytest.raises(BadInput, match="note"):
        load_reviewed(ready, document_id, {}, seen(ready, document_id, {}), "  ", TODAY)


def test_accepting_one_price_never_covers_another(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    accepted = seen(ready, document_id, {})
    higher = {"line 1 amount": "150.00", "subtotal": "150.00", "total": "150.00"}
    result = load_reviewed(ready, document_id, higher, accepted, "ok", TODAY)
    assert not result.saved
    assert "150.00" in result.reasons[0].message

    # The agreed price on file changing in between counts as well.
    Store(ready).save_shipment("A1", "acme", Decimal("80.00"), "EUR")
    assert not load_reviewed(ready, document_id, {}, accepted, "ok", TODAY).saved


def test_a_correction_is_kept_next_to_what_was_read(ready: Connection) -> None:
    [document_id] = send(ready, "INV-1,01/06/2026,EUR,A1,100.00,100.00,0.00,1OO.00\n")
    before = ready.execute("SELECT was_read, reasons FROM documents").fetchall()
    corrections = {"total": "100.00", "number": "INV-1"}
    assert load_reviewed(ready, document_id, corrections, [], "", TODAY).saved
    assert ready.execute("SELECT was_read, reasons FROM documents").fetchall() == before
    detail = look(ready, document_id, TODAY)
    assert detail.values["total"] == "100.00"
    assert detail.decisions[0].changes == [{"field": "total", "from": None, "to": "100.00"}]


def test_an_unknown_field_is_refused(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    with pytest.raises(BadInput):
        check_corrections(ready, document_id, {"line 9 amount": "1.00"}, TODAY)


def test_new_bank_details_are_accepted_for_one_invoice_only(ready: Connection) -> None:
    header = HEADER.replace("\n", ",IBAN\n")
    rows = [row(f"INV-{n}", f"B{n}").replace("\n", ",XX99\n") for n in (1, 2)]
    file = load_file(ready, (header + "".join(rows)).encode(), "b.csv", "banker", TODAY)
    first, second = Store(ready).document_ids(file.file_id)
    assert load_reviewed(ready, first, {}, seen(ready, first, {}), "Called them", TODAY).saved
    assert codes(ready, second) == ["bank_changed"]
    assert Store(ready).reference_for("banker", []).carrier_bank == "NL01"


def test_a_replacement_retires_the_first_invoice(ready: Connection) -> None:
    send(ready, row("INV-1", "A1"))
    [document_id] = send(ready, row("INV-1", "A1", "02/06/2026"))
    detail = look(ready, document_id, TODAY)
    assert detail.earlier is not None
    assert detail.earlier.values["issued_on"] == "2026-06-01"
    result = load_reviewed(ready, document_id, {}, seen(ready, document_id, {}), "New date", TODAY)
    assert result.saved
    assert ready.execute("SELECT id, replaced_by FROM invoices ORDER BY id").fetchall() == [
        (1, 2),
        (2, None),
    ]


def test_a_copy_loaded_meanwhile_makes_this_one_a_duplicate(ready: Connection) -> None:
    wrong = "INV-1,01/06/2026,EUR,A1,100.00,100.00,0.00,x\n"
    [document_id] = send(ready, wrong)
    send(ready, row("INV-1", "A1"))
    assert check_corrections(ready, document_id, {"total": "100.00"}, TODAY).duplicate
    assert load_reviewed(ready, document_id, {"total": "100.00"}, [], "", TODAY).saved
    assert look(ready, document_id, TODAY).outcome == "duplicate"
    assert count(ready, "invoices") == 1


def test_reasons_are_the_ones_that_hold_now(ready: Connection) -> None:
    [waiting] = send(ready, row("INV-1", "A1", amount="120.00"))
    send(ready, row("INV-2", "A1"))
    assert "shipment_already_billed" in codes(ready, waiting)


def test_two_people_at_once_give_one_invoice(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    accepted = seen(ready, document_id, {})
    start = threading.Barrier(2)
    results: list[str] = []

    def decide() -> None:
        with connect(TEST_URL) as own_connection:
            start.wait()
            try:
                load_reviewed(own_connection, document_id, {}, accepted, "ok", TODAY)
                results.append("saved")
            except Conflict:
                results.append("already decided")

    threads = [threading.Thread(target=decide) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["already decided", "saved"]
    assert count(ready, "invoices") == count(ready, "decisions") == 1


def test_a_crash_while_deciding_leaves_no_trace(
    ready: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    accepted = seen(ready, document_id, {})

    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("power cut")

    monkeypatch.setattr(Store, "save_decision", crash)
    with pytest.raises(RuntimeError):
        load_reviewed(ready, document_id, {}, accepted, "ok", TODAY)
    assert count(ready, "invoices") == 0
    assert look(ready, document_id, TODAY).outcome == "needs_person"


def test_nothing_loads_if_the_original_no_longer_reads_the_same(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    accepted = seen(ready, document_id, {})
    ready.execute("""UPDATE documents SET was_read = was_read || '{"number": "INV-7"}'""")
    with pytest.raises(Conflict, match="reads this file differently"):
        load_reviewed(ready, document_id, {}, accepted, "ok", TODAY)
    reject(ready, document_id, "Start again")


def test_rejecting(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    with pytest.raises(BadInput, match="note"):
        reject(ready, document_id, " ")
    reject(ready, document_id, "Not ours")
    assert look(ready, document_id, TODAY).outcome == "rejected"
    with pytest.raises(Conflict):
        reject(ready, document_id, "Again")


def test_a_document_that_does_not_exist(ready: Connection) -> None:
    with pytest.raises(LookupError):
        look(ready, 99, TODAY)


# Layouts


def send_new(conn: Connection, text: str) -> tuple[int, int]:
    file_id = load_file(conn, text.encode(), "new.csv", "new", TODAY).file_id
    return file_id, Store(conn).document_ids(file_id)[0]


def test_a_new_layout_is_suggested_previewed_and_then_used(ready: Connection) -> None:
    text = HEADER + row("INV-1", "N1") + row("INV-2", "N2") + row("INV-3", "N9")
    file_id, stopped = send_new(ready, text)
    assert look(ready, stopped, TODAY).needs_layout
    layout = suggest_layout(ready, file_id)
    assert layout.header == HEADER.strip().split(",")
    assert (layout.attempt, layout.carrier_id, layout.has_layout) == (1, "new", False)

    total, first_three = preview_layout(ready, file_id, COLUMN_MAP)
    assert total == 3
    assert first_three[0].invoice.number == "INV-1"
    assert Store(ready).column_map("new") is None

    result = read_again(ready, file_id, 1, "new", COLUMN_MAP, TODAY, no_bank_details=True)
    assert [item.outcome for item in result.documents] == ["loaded", "loaded", "needs_person"]
    assert Store(ready).column_map("new") == COLUMN_MAP
    assert dict(Store(ready).outcome_counts()) == {"loaded": 2, "needs_person": 1}
    # The first attempt is still there, with what was done about it.
    assert count(ready, "documents") == 4
    assert look(ready, stopped, TODAY).decisions[0].action == "read_again"
    with pytest.raises(Conflict):
        reject(ready, stopped, "Too late")


def test_two_tabs_reading_the_same_file_again(ready: Connection) -> None:
    file_id, _ = send_new(ready, HEADER + row("INV-1", "N1"))
    read_again(ready, file_id, 1, "new", COLUMN_MAP, TODAY, no_bank_details=True)
    with pytest.raises(Conflict):
        read_again(ready, file_id, 1, "new", COLUMN_MAP, TODAY, no_bank_details=True)


def test_an_old_tab_when_the_second_try_stopped_as_well(ready: Connection) -> None:
    file_id, _ = send_new(ready, "Wrong,Header\n1,2\n")
    again = read_again(ready, file_id, 1, "acme", None, TODAY)
    assert again.documents[0].reasons[0].code == "no_column_map"
    with pytest.raises(Conflict, match="since you opened it"):
        read_again(ready, file_id, 1, "acme", None, TODAY)


def test_a_file_that_gave_invoices_cannot_be_read_again(ready: Connection) -> None:
    file_id = load_file(ready, (HEADER + row("INV-1", "A1")).encode(), "a", "acme", TODAY).file_id
    with pytest.raises(Conflict):
        read_again(ready, file_id, 1, "acme", COLUMN_MAP, TODAY)


def test_a_file_from_an_unknown_carrier_can_be_given_to_the_right_one(ready: Connection) -> None:
    text = HEADER + row("INV-1", "A1")
    file_id = load_file(ready, text.encode(), "x.csv", "typo", TODAY).file_id
    with pytest.raises(BadInput):
        read_again(ready, file_id, 1, "typo", None, TODAY)
    result = read_again(ready, file_id, 1, "acme", None, TODAY)
    assert [item.outcome for item in result.documents] == ["loaded"]


@pytest.mark.parametrize(
    "broken",
    [
        replace(COLUMN_MAP, columns={**COLUMNS, "total": "Nowhere"}),
        replace(COLUMN_MAP, columns={**COLUMNS, "total": "Net"}),
        replace(COLUMN_MAP, columns={"number": "No"}),
        replace(COLUMN_MAP, columns={**COLUMNS, "surprise": "Net"}),
        replace(COLUMN_MAP, delimiter="x"),
        replace(COLUMN_MAP, encoding="rot13"),
    ],
)
def test_a_map_that_cannot_work_is_refused(ready: Connection, broken: ColumnMap) -> None:
    file_id, _ = send_new(ready, HEADER + row("INV-1", "N1"))
    with pytest.raises(BadInput):
        preview_layout(ready, file_id, broken)
    with pytest.raises(BadInput):
        read_again(ready, file_id, 1, "new", broken, TODAY)
    assert Store(ready).column_map("new") is None


def test_correcting_the_number_to_one_we_have_shows_that_invoice(ready: Connection) -> None:
    send(ready, row("INV-1", "A1"))
    [document_id] = send(ready, row("INV-7", "A2", amount="120.00"))
    assert check_corrections(ready, document_id, {}, TODAY).earlier is None
    checked = check_corrections(ready, document_id, {"number": "INV-1"}, TODAY)
    assert checked.earlier is not None
    assert checked.earlier.values["line 1 shipment"] == "A1"
