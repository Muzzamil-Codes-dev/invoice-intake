from dataclasses import replace
from datetime import date
from decimal import Decimal

from evaluation.score import Judged, Key, kinds, score, show, true_values
from invoice_intake.model import Invoice, Line

VALUES = {"number": "INV-1", "total": "120.00"}
CLEAN = Judged("loaded", (), VALUES)
DUPLICATE = Judged("duplicate", (), None)
STOPPED = Judged("needs_person", ("bank_changed", "price_differs"), None)
LABELS: dict[Key, Judged] = {
    ("a.csv", 1): CLEAN,
    ("a.csv", 2): CLEAN,
    ("b.csv", 1): DUPLICATE,
    ("c.csv", 1): STOPPED,
}


def test_a_perfect_run() -> None:
    result = score(LABELS, LABELS)
    assert result.wrongly_loaded == 0
    assert result.duplicates_caught == (1, 1)
    assert result.clean_loaded == (2, 2)
    assert result.right_reason == (1, 1)


def test_a_wrong_stored_total_is_wrongly_loaded_and_not_a_success() -> None:
    wrong = replace(CLEAN, invoice={"number": "INV-1", "total": "12.00"})
    result = score(LABELS, {**LABELS, ("a.csv", 1): wrong})
    assert result.wrongly_loaded == 1
    assert result.clean_loaded == (1, 2)


def test_loading_something_that_should_stop() -> None:
    result = score(LABELS, {**LABELS, ("b.csv", 1): CLEAN, ("c.csv", 1): CLEAN})
    assert result.wrongly_loaded == 2
    assert result.duplicates_caught == (0, 1)
    assert result.right_reason == (0, 1)


def test_a_reason_too_few_or_too_many_is_not_the_right_reason() -> None:
    for codes in [("bank_changed",), ("bank_changed", "credit_note", "price_differs")]:
        result = score(LABELS, {**LABELS, ("c.csv", 1): replace(STOPPED, codes=codes)})
        assert result.right_reason == (0, 1)


def test_stopping_a_clean_invoice_costs_only_the_clean_number() -> None:
    result = score(LABELS, {**LABELS, ("a.csv", 2): STOPPED})
    assert result.wrongly_loaded == 0
    assert result.clean_loaded == (1, 2)
    assert result.right_reason == (1, 1)


def test_a_missing_document_counts_against_the_score() -> None:
    result = score(LABELS, {("a.csv", 1): CLEAN})
    assert result.clean_loaded == (1, 2)
    assert result.duplicates_caught == (0, 1)
    assert result.right_reason == (0, 1)


def test_an_extra_loaded_document_is_wrongly_loaded() -> None:
    assert score(LABELS, {**LABELS, ("a.csv", 3): CLEAN}).wrongly_loaded == 1


def test_every_difference_is_counted_even_an_extra_stopped_document() -> None:
    assert score(LABELS, LABELS).mismatches == 0
    assert score(LABELS, {**LABELS, ("a.csv", 3): STOPPED}).mismatches == 1


def test_stored_values_are_compared_as_exact_text() -> None:
    line = Line("S1", "Freight", Decimal("100.00"))
    invoice = Invoice(
        "acme", "INV-1", date(2026, 4, 3), "EUR", (line,),
        Decimal("100.00"), Decimal("20.00"), Decimal("120.00"), None,
    )  # fmt: skip
    assert true_values(invoice) == {
        "number": "INV-1",
        "issued_on": "2026-04-03",
        "currency": "EUR",
        "subtotal": "100.00",
        "tax": "20.00",
        "total": "120.00",
        "bank_account": None,
        "lines": [{"shipment_ref": "S1", "description": "Freight", "amount": "100.00"}],
    }


def test_the_same_reason_on_two_lines_is_one_kind_of_reason() -> None:
    assert kinds(["price_differs", "bank_changed", "price_differs"]) == STOPPED.codes


def test_a_known_miss_may_stop_an_invoice_but_never_load_a_wrong_one() -> None:
    right = Judged("loaded", (), {"total": "1.00"})
    stopped = Judged("needs_person", ("bank_unread",), None)
    wrong = Judged("loaded", (), {"total": "9.00"})
    labels = {("a.pdf", 1): right}
    known = frozenset({"a.pdf"})
    assert show("x", labels, {("a.pdf", 1): stopped}, known) == 0
    assert show("x", labels, {("a.pdf", 1): stopped}) == 1
    assert show("x", labels, {("a.pdf", 1): wrong}, known) == 1
