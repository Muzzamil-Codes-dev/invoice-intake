from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from invoice_intake.decide import Earlier, decide
from invoice_intake.model import (
    COLUMNS_SHIFTED,
    MAY_ACCEPT,
    Invoice,
    Line,
    Reading,
    nothing_read,
    reason,
)

FREIGHT = Line("S1", "Freight", Decimal("100.00"))
FUEL = Line("S2", "Fuel", Decimal("50.00"))
INVOICE = Invoice(
    carrier_id="acme",
    number="A-1",
    issued_on=date(2026, 4, 3),
    currency="EUR",
    lines=(FREIGHT, FUEL),
    subtotal=Decimal("150.00"),
    tax=Decimal("30.00"),
    total=Decimal("180.00"),
    bank_account="NL01 0001",
)
CLEAN = Reading(INVOICE, ())
EARLIER = Earlier(7, INVOICE)
BILLED = reason("shipment_already_billed", "Shipment S1 has already been billed.")


def test_no_reasons_is_loaded() -> None:
    decision = decide(CLEAN, [], None)
    assert (decision.outcome, decision.reasons, decision.duplicate_of) == ("loaded", (), None)


@pytest.mark.parametrize("code", MAY_ACCEPT)
def test_any_reason_at_all_is_never_loaded(code: str) -> None:
    found = reason(code, "Something is wrong.")
    expected = "rejected" if code in ("unreadable_file", "empty_file") else "needs_person"
    for decision in (decide(CLEAN, [found], None), decide(Reading(INVOICE, (found,)), [], None)):
        assert decision.outcome == expected
        assert decision.reasons == (found,)


def test_reading_problems_come_before_check_reasons() -> None:
    problem = reason("bad_value", "The date cannot be read.", "issued_on")
    assert decide(Reading(INVOICE, (problem,)), [BILLED], None).reasons == (problem, BILLED)


def test_an_unreadable_total_is_not_also_missing() -> None:
    problem = reason("bad_value", "The total cannot be read.", "total")
    total = reason("missing_field", "There is no total.", "total")
    tax = reason("missing_field", "There is no tax.", "tax")
    credit = reason("credit_note", "This is a credit note.", "total")
    decision = decide(Reading(INVOICE, (problem,)), [total, tax, credit], None)
    assert decision.reasons == (problem, tax, credit)


def test_a_copy_is_a_duplicate_even_when_its_shipments_are_already_billed() -> None:
    decision = decide(CLEAN, [BILLED], EARLIER)
    assert (decision.outcome, decision.reasons, decision.duplicate_of) == ("duplicate", (), 7)


@pytest.mark.parametrize(
    "change",
    [
        {"number": "a1"},
        {"bank_account": "nl010001"},
        {"total": Decimal("180")},
        {"lines": (FUEL, FREIGHT)},
        {"lines": (Line(" s1", " FREIGHT ", Decimal("100")), FUEL)},
    ],
)
def test_the_same_content_written_differently_is_a_duplicate(change: dict[str, Any]) -> None:
    assert decide(Reading(replace(INVOICE, **change), ()), [], EARLIER).outcome == "duplicate"


@pytest.mark.parametrize(
    "change",
    [
        {"carrier_id": "other"},
        {"number": "A-01"},
        {"issued_on": date(2026, 4, 4)},
        {"currency": "USD"},
        {"subtotal": Decimal("150.01")},
        {"tax": Decimal("30.01")},
        {"total": Decimal("180.01")},
        {"bank_account": "NL01 0002"},
        {"bank_account": None},
        {"lines": (FREIGHT,)},
        {"lines": (FREIGHT, FUEL, FUEL)},
        {"lines": (FREIGHT, replace(FUEL, shipment_ref="S3"))},
        {"lines": (FREIGHT, replace(FUEL, description="Toll"))},
        {"lines": (FREIGHT, replace(FUEL, amount=Decimal("50.01")))},
    ],
)
def test_the_same_number_with_other_content_needs_a_person(change: dict[str, Any]) -> None:
    decision = decide(Reading(replace(INVOICE, **change), ()), [BILLED], EARLIER)
    assert decision.outcome == "needs_person"
    assert [item.code for item in decision.reasons] == [
        "shipment_already_billed",
        "same_number_different_content",
    ]
    assert decision.duplicate_of is None


def test_a_repeated_line_counts() -> None:
    earlier = Earlier(7, replace(INVOICE, lines=(FREIGHT, FREIGHT, FUEL)))
    copy = Reading(replace(INVOICE, lines=(FREIGHT, FUEL, FUEL)), ())
    assert decide(copy, [], earlier).outcome == "needs_person"


def test_a_copy_with_a_reading_problem_is_not_called_a_duplicate() -> None:
    problem = reason("bad_value", "Line 1 has too many values.", "line 1 amount")
    decision = decide(Reading(INVOICE, (problem,)), [], EARLIER)
    assert decision.outcome == "needs_person"
    assert [item.code for item in decision.reasons] == [
        "bad_value",
        "same_number_different_content",
    ]


def test_a_row_with_shifted_columns_does_not_also_list_everything_as_missing() -> None:
    shifted = reason("bad_value", "Line 1 has too few values.", COLUMNS_SHIFTED)
    missing = reason("missing_field", "There is no total.", "total")
    reading = Reading(nothing_read("acme", shifted).invoice, (shifted,))
    assert decide(reading, [missing], None).reasons == (shifted,)
