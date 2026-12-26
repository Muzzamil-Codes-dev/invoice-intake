from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from invoice_intake.checks import PRICE_TOLERANCE, Reference, Shipment, check, shipment_key
from invoice_intake.model import Invoice, Line, Reason

TODAY = date(2026, 4, 10)
S1 = Shipment("S1", "acme", Decimal("100.00"), "EUR")
S2 = Shipment("S2", "acme", Decimal("50.00"), "EUR")
ON_FILE = Reference("NL01 BANK 0001", True, {"S1": S1, "S2": S2})
CLEAN = Invoice(
    carrier_id="acme",
    number="A-1",
    issued_on=date(2026, 4, 3),
    currency="EUR",
    lines=(Line("S1", "Freight", Decimal("100.00")), Line("S2", "Freight", Decimal("50.00"))),
    subtotal=Decimal("150.00"),
    tax=Decimal("30.00"),
    total=Decimal("180.00"),
    bank_account="NL01 BANK 0001",
)


def run(invoice: Invoice, ref: Reference = ON_FILE) -> list[Reason]:
    return check(invoice, ref, TODAY, PRICE_TOLERANCE)


def codes(invoice: Invoice, ref: Reference = ON_FILE) -> list[str]:
    return [found.code for found in run(invoice, ref)]


def one_line(amount: str, ref: str = "S1") -> Invoice:
    """An invoice without tax whose sums are right, whatever the amount."""
    value = Decimal(amount)
    lines = (Line(ref, "Freight", value),)
    return replace(CLEAN, lines=lines, subtotal=value, tax=Decimal("0"), total=value)


def with_shipment(shipment: Shipment) -> Reference:
    return replace(ON_FILE, shipments={shipment_key(shipment.ref): shipment})


def test_a_clean_invoice_has_no_reasons() -> None:
    assert run(CLEAN) == []


@pytest.mark.parametrize("field", ["number", "issued_on", "currency", "subtotal", "tax", "total"])
def test_a_required_field_that_is_missing(field: str) -> None:
    change: dict[str, Any] = {field: None}
    [found] = run(replace(CLEAN, **change))
    assert (found.code, found.field, found.may_accept) == ("missing_field", field, False)


def test_an_invoice_without_lines() -> None:
    [found] = run(replace(CLEAN, lines=()))
    assert (found.code, found.field) == ("missing_field", "lines")


def test_each_missing_part_of_a_line_is_named() -> None:
    found = run(replace(CLEAN, lines=(CLEAN.lines[0], Line(None, "", None))))
    assert [(item.code, item.field) for item in found] == [
        ("missing_field", "line 2 shipment"),
        ("missing_field", "line 2 amount"),
    ]


def test_a_blank_shipment_or_number_is_missing() -> None:
    lines = (replace(CLEAN.lines[0], shipment_ref="  "), CLEAN.lines[1])
    found = run(replace(CLEAN, number=" - ", lines=lines))
    assert [item.field for item in found] == ["number", "line 1 shipment"]


def test_a_tax_of_zero_is_not_missing() -> None:
    assert codes(one_line("100.00")) == []


def test_lines_that_do_not_add_up() -> None:
    [found] = run(replace(CLEAN, subtotal=Decimal("141.00"), total=Decimal("171.00")))
    assert (found.code, found.field) == ("lines_do_not_add_up", "subtotal")
    assert found.message == "The lines add up to 150.00, but the subtotal says 141.00."


def test_a_total_that_does_not_add_up() -> None:
    [found] = run(replace(CLEAN, total=Decimal("190.00")))
    assert (found.code, found.field) == ("total_does_not_add_up", "total")
    assert found.message == "The subtotal plus tax is 180.00, but the total says 190.00."


def test_one_cent_off_in_a_sum_fails() -> None:
    assert codes(replace(CLEAN, total=Decimal("180.01"))) == ["total_does_not_add_up"]
    one_cent_less = replace(CLEAN, subtotal=Decimal("149.99"), total=Decimal("179.99"))
    assert codes(one_cent_less) == ["lines_do_not_add_up"]


@pytest.mark.parametrize(("day", "expected"), [(10, []), (11, []), (12, ["date_in_future"])])
def test_a_date_may_be_one_day_ahead(day: int, expected: list[str]) -> None:
    assert codes(replace(CLEAN, issued_on=date(2026, 4, day))) == expected


def test_an_unknown_carrier_skips_the_bank_and_shipment_checks() -> None:
    assert codes(CLEAN, Reference(None, False, {})) == ["carrier_unknown"]


def test_an_unknown_carrier_still_has_its_sums_checked() -> None:
    wrong = replace(CLEAN, total=Decimal("190.00"))
    assert set(codes(wrong, Reference(None, False, {}))) == {
        "carrier_unknown",
        "total_does_not_add_up",
    }


def test_an_unknown_shipment() -> None:
    [found] = run(one_line("100.00", ref="S9"))
    assert (found.code, found.field) == ("shipment_unknown", "line 1 shipment")


def test_shipments_are_found_whatever_the_case_or_outer_spaces() -> None:
    assert shipment_key(" s1 ") == "S1"
    assert codes(one_line("100.00", ref=" s1 ")) == []


def test_a_shipment_of_another_carrier_keeps_what_we_agreed_to_itself() -> None:
    other = Shipment("S1", "rival", Decimal("77.77"), "USD")
    whose, price = run(one_line("100.00"), with_shipment(other))
    assert (whose.code, price.code) == ("shipment_of_other_carrier", "price_differs")
    for found in (whose, price):
        assert "rival" not in found.message
        assert "77.77" not in found.message


def test_a_shipment_that_was_billed_before() -> None:
    [found] = run(one_line("100.00"), replace(ON_FILE, billed=frozenset({"S1"})))
    assert (found.code, found.field) == ("shipment_already_billed", "line 1 shipment")


def test_the_same_shipment_twice_in_one_invoice() -> None:
    line = CLEAN.lines[0]
    twice = replace(
        CLEAN,
        lines=(line, replace(line, shipment_ref="s1")),
        subtotal=Decimal("200.00"),
        total=Decimal("230.00"),
    )
    [found] = run(twice)
    assert (found.code, found.field) == ("shipment_already_billed", "line 2 shipment")


@pytest.mark.parametrize("amount", ["99.50", "100.50"])
def test_a_price_exactly_at_the_tolerance_passes(amount: str) -> None:
    assert codes(one_line(amount)) == []


@pytest.mark.parametrize("amount", ["99.49", "100.51"])
def test_a_price_one_cent_past_the_tolerance_fails(amount: str) -> None:
    [found] = run(one_line(amount))
    assert (found.code, found.field) == ("price_differs", "line 1 amount")
    assert amount in found.message
    assert "100.00" in found.message


def test_an_agreed_price_in_another_currency() -> None:
    [found] = run(one_line("100.00"), with_shipment(replace(S1, currency="USD")))
    assert found.code == "price_differs"
    assert "EUR" in found.message
    assert "USD" in found.message


def test_a_negative_total_is_a_credit_note() -> None:
    found = run(one_line("-100.00"))
    assert [item.code for item in found if item.field == "total"] == ["credit_note"]


@pytest.mark.parametrize("account", ["nl01bank0001", " NL01 BANK\u00a00001\t", None, " "])
def test_bank_details_that_pass(account: str | None) -> None:
    assert codes(replace(CLEAN, bank_account=account)) == []


@pytest.mark.parametrize("on_file", ["NL99 BANK 9999", None])
def test_changed_bank_details_are_never_repeated(on_file: str | None) -> None:
    [found] = run(CLEAN, replace(ON_FILE, carrier_bank=on_file))
    assert (found.code, found.field) == ("bank_changed", "bank_account")
    assert "BANK" not in found.message


def test_no_bank_details_anywhere_pass() -> None:
    assert codes(replace(CLEAN, bank_account=None), replace(ON_FILE, carrier_bank=None)) == []


def test_every_reason_is_returned() -> None:
    wrong = replace(CLEAN, total=Decimal("190.00"), bank_account="XX99")
    assert set(codes(wrong)) == {"total_does_not_add_up", "bank_changed"}


@pytest.mark.parametrize(
    ("subtotal", "tax", "stops"),
    [
        ("100.00", "100.01", True),
        ("100.00", "-60.00", True),
        ("0.00", "5.00", True),
        ("100.00", "100.00", False),
        ("-100.00", "-20.00", False),
    ],
)
def test_tax_that_cannot_be_right(subtotal: str, tax: str, stops: bool) -> None:
    net, vat = Decimal(subtotal), Decimal(tax)
    invoice = replace(CLEAN, subtotal=net, tax=vat, total=net + vat)
    assert ("tax" in [item.field for item in run(invoice) if item.code == "bad_value"]) == stops
