"""Ways past a person that a review found. Each of these once worked."""

import threading
from dataclasses import replace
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
    read_again,
    reject,
    suggest_layout,
)
from invoice_intake.store import Connection, Store, connect
from tests.conftest import TEST_URL
from tests.test_intake import COLUMN_MAP, HEADER, count, row
from tests.test_review import TODAY, WITH_BANK, codes, ready, seen, send, send_new

__all__ = ["ready"]
BANK_HEADER = HEADER.replace("\n", ",IBAN\n")


def send_with_bank(conn: Connection, line: str) -> int:
    file = load_file(conn, (BANK_HEADER + line).encode(), "b.csv", "banker", TODAY)
    return Store(conn).document_ids(file.file_id)[0]


# Paying twice


def test_a_shipment_of_another_carrier_also_says_it_was_billed_and_its_price(
    ready: Connection,
) -> None:
    send(ready, row("INV-1", "A1"))
    document_id = send_with_bank(ready, row("BB1", "A1", amount="999.00").replace("\n", ",NL01\n"))
    assert set(codes(ready, document_id)) == {
        "shipment_of_other_carrier",
        "shipment_already_billed",
        "price_differs",
    }


def test_an_unknown_shipment_that_was_accepted_once_counts_as_billed(ready: Connection) -> None:
    [first] = send(ready, row("INV-1", "ZZ9"))
    assert load_reviewed(ready, first, {}, seen(ready, first, {}), "Known job", TODAY).saved
    [second] = send(ready, row("INV-2", "ZZ9"))
    assert set(codes(ready, second)) == {"shipment_unknown", "shipment_already_billed"}


# Bank details


@pytest.mark.parametrize("typed", ["", "NL01"])
def test_typing_over_strange_bank_details_does_not_silence_them(
    ready: Connection, typed: str
) -> None:
    document_id = send_with_bank(ready, row("BB1", "B1").replace("\n", ",EVIL\n"))
    corrections = {"bank_account": typed}
    assert not load_reviewed(ready, document_id, corrections, [], "", TODAY).saved
    accepted = seen(ready, document_id, corrections)
    assert [item["code"] for item in accepted] == ["bank_changed"]
    assert load_reviewed(ready, document_id, corrections, accepted, "Called", TODAY).saved


def test_a_shifted_row_still_asks_about_its_bank_details(ready: Connection) -> None:
    line = "BB1,01/06/2026,EUR,B1,100.00,100.00,0.00,100.00,EVIL,extra\n"
    document_id = send_with_bank(ready, line)
    typed = {
        "number": "BB1",
        "issued_on": "2026-06-01",
        "currency": "EUR",
        "line 1 shipment": "B1",
        "line 1 amount": "100.00",
        "subtotal": "100.00",
        "tax": "0.00",
        "total": "100.00",
    }
    left = check_corrections(ready, document_id, typed, TODAY).reasons
    assert [(item.code, item.field, item.may_accept) for item in left] == [
        ("bank_unread", "bank_account", True)
    ]
    evil = check_corrections(ready, document_id, {**typed, "bank_account": "EVIL"}, TODAY).reasons
    assert [item.code for item in evil] == ["bank_changed"]
    same = check_corrections(ready, document_id, {**typed, "bank_account": "NL01"}, TODAY).reasons
    assert same == ()


@pytest.mark.parametrize(
    ("header", "line"),
    [
        (HEADER.replace("\n", ",IBAN,Notes\n"), row("BB1", "B1").replace("\n", ",{}EVIL,\n")),
        (HEADER.replace("\n", ",IBAN,Notes,More\n"), row("BB1", "B1").replace("\n", ",{}EVIL,,\n")),
        (
            "Date,Cur,Amount,Net,Tax,Total,Ship,IBAN,No,Notes\n",
            "01/06/2026,EUR,100.00,100.00,0.00,100.00,B1,{}EVIL,BB1,\n",
        ),
    ],
)
@pytest.mark.parametrize("commas", ["", ",", ",,"])
def test_extra_commas_before_a_changed_account_never_load_the_invoice(
    ready: Connection, header: str, line: str, commas: str
) -> None:
    text = header + line.format(commas)
    file = load_file(ready, text.encode(), "b.csv", "banker", TODAY)
    [decision] = file.documents
    assert decision.outcome == "needs_person"
    expected = ("bad_value", "columns") if commas else ("bank_changed", "bank_account")
    assert (decision.reasons[0].code, decision.reasons[0].field) == expected
    assert count(ready, "invoices") == 0


def test_a_comma_at_the_end_of_a_row_without_bank_details_still_loads(ready: Connection) -> None:
    header = HEADER.replace("\n", ",IBAN,Notes\n")
    text = header + row("BB1", "B1").replace("\n", ",,,\n")
    [decision] = load_file(ready, text.encode(), "b.csv", "banker", TODAY).documents
    assert decision.outcome == "loaded"


def test_an_account_where_the_number_belongs_is_never_loaded_as_the_number(
    ready: Connection,
) -> None:
    line = "NL01,NEW-ACCOUNT-5,BB1,01/06/2026,EUR,B1,100.00,100.00,0.00,100.00\n"
    header = "IBAN," + HEADER
    file = load_file(ready, (header + line).encode(), "b.csv", "banker", TODAY)
    [document_id] = Store(ready).document_ids(file.file_id)
    typed = {
        "issued_on": "2026-06-01",
        "currency": "EUR",
        "line 1 shipment": "B1",
        "line 1 amount": "100.00",
        "subtotal": "100.00",
        "tax": "0.00",
        "total": "100.00",
        "bank_account": "NL01",
    }
    result = load_reviewed(ready, document_id, typed, [], "", TODAY)
    assert [(item.code, item.field) for item in result.reasons] == [("missing_field", "number")]
    assert load_reviewed(ready, document_id, {**typed, "number": "BB1"}, [], "", TODAY).saved
    kept = ready.execute("SELECT was_read::text FROM documents").fetchall()
    assert "NEW-ACCOUNT-5" not in str(kept)


# Layouts


def test_a_layout_without_bank_details_needs_a_clear_yes(ready: Connection) -> None:
    file_id, _ = send_new(ready, HEADER + row("INV-1", "N1"))
    with pytest.raises(BadInput, match="bank details"):
        read_again(ready, file_id, 1, "new", COLUMN_MAP, TODAY)
    assert Store(ready).column_map("new") is None
    read_again(ready, file_id, 1, "new", COLUMN_MAP, TODAY, no_bank_details=True)
    assert Store(ready).column_map("new") == COLUMN_MAP


def test_a_column_that_looks_like_bank_details_is_pointed_out(ready: Connection) -> None:
    header = HEADER.replace("\n", ",IBAN number\n")
    file_id, _ = send_new(ready, header + row("INV-1", "N1").replace("\n", ",EVIL\n"))
    assert "bank_account" in suggest_layout(ready, file_id).unsure


def test_the_second_person_cannot_replace_a_layout_they_never_saw(ready: Connection) -> None:
    text = HEADER + "{},03/04/2026,EUR,{},100.00,100.00,0.00,100.00\n"
    first, _ = send_new(ready, text.format("INV-1", "N1"))
    second, _ = send_new(ready, text.format("INV-2", "N2"))
    read_again(ready, first, 1, "new", COLUMN_MAP, TODAY, no_bank_details=True)
    month_first = replace(COLUMN_MAP, date_order="mdy")
    with pytest.raises(Conflict, match="layout"):
        read_again(ready, second, 1, "new", month_first, TODAY, no_bank_details=True)
    assert Store(ready).column_map("new") == COLUMN_MAP

    now = {carrier[0]: carrier[2] for carrier in Store(ready).carriers()}["new"]
    read_again(ready, second, 1, "new", month_first, TODAY, replaces=now, no_bank_details=True)
    assert Store(ready).column_map("new") == month_first


def test_another_separator_with_quotes_is_a_new_layout_not_damage(ready: Connection) -> None:
    text = (HEADER + row("INV-1", "A1")).strip()
    quoted = "\n".join(
        ";".join(f'"{cell}"' for cell in line.split(",")) for line in text.split("\n")
    )
    file_id = load_file(ready, quoted.encode(), "q.csv", "acme", TODAY).file_id
    [document_id] = Store(ready).document_ids(file_id)
    assert codes(ready, document_id) == ["no_column_map"]
    assert suggest_layout(ready, file_id).map.delimiter == ";"


# The same file again


def test_a_file_sent_again_after_a_correction_is_a_duplicate(ready: Connection) -> None:
    wrong = "INV-1,01/06/2026,EUR,A1,100.00,100.00,0.00,101.00\n"
    [first] = send(ready, wrong)
    [waiting] = send(ready, wrong)
    assert load_reviewed(ready, first, {"total": "100.00"}, [], "", TODAY).saved
    [again] = send(ready, wrong)
    assert look(ready, again, TODAY).outcome == "duplicate"
    assert look(ready, waiting, TODAY).duplicate


def test_a_replaced_invoice_cannot_come_back_by_sending_its_file_again(ready: Connection) -> None:
    send(ready, row("INV-1", "A1"))
    [newer] = send(ready, row("INV-1", "A1", "02/06/2026"))
    load_reviewed(ready, newer, {}, seen(ready, newer, {}), "New date", TODAY)
    [again] = send(ready, row("INV-1", "A1"))
    assert look(ready, again, TODAY).outcome == "duplicate"


def test_a_rejected_file_can_be_sent_again(ready: Connection) -> None:
    [first] = send(ready, row("INV-1", "A1", amount="120.00"))
    reject(ready, first, "Too early")
    [again] = send(ready, row("INV-1", "A1", amount="120.00"))
    assert codes(ready, again) == ["price_differs"]


# Odd input


def test_a_number_with_another_kind_of_dash_is_the_same_number(ready: Connection) -> None:
    send(ready, row("INV-1", "A1"))
    [document_id] = send(ready, row("INV\u20131", "A2"))
    assert "same_number_different_content" in codes(ready, document_id)


def test_a_shipment_number_of_absurd_length_has_to_be_corrected(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A" * 1500))
    [reason] = look(ready, document_id, TODAY).reasons
    assert (reason.code, reason.may_accept) == ("bad_value", False)
    assert "AAAA" not in reason.message


# Promises that no test held on to


def test_accepting_more_than_what_is_left_loads_nothing(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    extra = {"code": "bank_changed", "field": "bank_account", "message": "Something else"}
    accepted = [*seen(ready, document_id, {}), extra]
    assert not load_reviewed(ready, document_id, {}, accepted, "ok", TODAY).saved


def test_the_price_tolerance_that_was_set_is_used_when_loading(ready: Connection) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="105.00"))
    assert not load_reviewed(ready, document_id, {}, [], "", TODAY).saved
    assert load_reviewed(ready, document_id, {}, [], "", TODAY, Decimal("5.00")).saved


def test_an_older_attempt_is_no_longer_waiting(ready: Connection) -> None:
    file_id, _ = send_new(ready, "Wrong,Header\n1,2\n")
    read_again(ready, file_id, 1, "acme", None, TODAY)
    assert len(Store(ready).waiting()) == 1


@pytest.mark.parametrize("held", ["carriers", "documents"])
def test_a_decision_waits_for_whoever_is_deciding(ready: Connection, held: str) -> None:
    [document_id] = send(ready, row("INV-1", "A1", amount="120.00"))
    lock = f"SELECT 1 FROM {held} WHERE id::text = %s FOR UPDATE"
    key = "acme" if held == "carriers" else str(document_id)
    done = threading.Event()

    def decide() -> None:
        with connect(TEST_URL) as own_connection:
            reject(own_connection, document_id, "Not ours")
        done.set()

    thread = threading.Thread(target=decide)
    with ready.transaction():
        ready.execute(lock, (key,))
        thread.start()
        assert not done.wait(0.3)
    thread.join()
    assert done.is_set()
    assert count(ready, "decisions") == 1


def test_the_saved_layout_may_be_used_without_saying_anything_more(ready: Connection) -> None:
    text = BANK_HEADER + row("BB1", "B1").replace("\n", ",NL01\n")
    file_id = load_file(ready, text.encode(), "x.csv", "typo", TODAY).file_id
    result = read_again(ready, file_id, 1, "banker", None, TODAY)
    assert [item.outcome for item in result.documents] == ["loaded"]
    assert isinstance(Store(ready).column_map("banker"), ColumnMap)
    assert Store(ready).column_map("banker") == WITH_BANK


def test_rejecting_a_file_that_someone_reads_again_at_that_moment(ready: Connection) -> None:
    # Reading again can be for another carrier, so the carrier's lock alone does not help.
    file_id, document_id = send_new(ready, HEADER + row("INV-1", "A1"))
    results: list[str] = []

    def try_to_reject() -> None:
        with connect(TEST_URL) as own_connection:
            try:
                reject(own_connection, document_id, "Not ours")
                results.append("rejected")
            except Conflict:
                results.append("too late")

    thread = threading.Thread(target=try_to_reject)
    with ready.transaction():
        read_again(ready, file_id, 1, "acme", None, TODAY)
        thread.start()
        thread.join(0.3)
    thread.join()
    assert results == ["too late"]
