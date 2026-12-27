from copy import deepcopy
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from invoice_intake.checks import Reference, check
from invoice_intake.correct import apply_corrections
from invoice_intake.csv_reader import ColumnMap, read_csv
from invoice_intake.decide import decide
from invoice_intake.model import COLUMNS_SHIFTED, Reading

MAP = ColumnMap(
    {
        "number": "Inv No",
        "issued_on": "Date",
        "currency": "Cur",
        "shipment_ref": "Shipment",
        "description": "Details",
        "amount": "Amount",
        "subtotal": "Net",
        "tax": "VAT",
        "total": "Gross",
        "bank_account": "IBAN",
    },
    date_order="dmy",
    decimal_mark=",",
    delimiter=";",
    encoding="utf-8",
)
HEADER = "Inv No;Date;Cur;Shipment;Details;Amount;Net;VAT;Gross;IBAN\n"
FIRST = "A-1;03/04/2026;EUR;S1;Freight;100,00;150,00;30,00;180,00;NL01\n"
SECOND = "A-1;03/04/2026;EUR;S2;Fuel;50,00;150,00;30,00;180,00;NL01\n"


def read(text: str = FIRST + SECOND) -> Reading:
    [reading] = read_csv((HEADER + text).encode(), "acme", MAP)
    return reading


def found(reading: Reading) -> list[tuple[str, str | None]]:
    return [(problem.code, problem.field) for problem in reading.problems]


def reasons_after(reading: Reading) -> list[tuple[str, str | None]]:
    """What a person would see: the reading problems and the checks together."""
    on_file = Reference(carrier_bank="NL01", carrier_known=True, shipments={})
    checked = check(reading.invoice, on_file, date(2026, 5, 1), Decimal("0.50"))
    return [
        (item.code, item.field)
        for item in decide(reading, checked, None).reasons
        if item.code != "shipment_unknown"
    ]


def test_every_field_can_be_corrected() -> None:
    reading = read()
    corrected = apply_corrections(
        reading,
        {
            "number": " B-2 ",
            "issued_on": "2026-04-05",
            "currency": "usd",
            "subtotal": "1,150.00",
            "tax": "0.00",
            "total": "1150.00",
            "bank_account": "NL02",
            "line 1 shipment": "S9",
            "line 2 description": "Fuel, April",
            "line 2 amount": "1050",
        },
    )
    invoice = corrected.invoice
    assert (invoice.number, invoice.issued_on) == ("B-2", date(2026, 4, 5))
    assert (invoice.currency, invoice.bank_account) == ("USD", "NL02")
    assert (invoice.subtotal, invoice.tax, invoice.total) == (
        Decimal(1150),
        Decimal(0),
        Decimal(1150),
    )
    first, second = invoice.lines
    assert (first.shipment_ref, first.description, first.amount) == ("S9", "Freight", Decimal(100))
    assert (second.shipment_ref, second.description, second.amount) == (
        "S2",
        "Fuel, April",
        Decimal(1050),
    )
    assert corrected.problems == ()
    assert invoice.carrier_id == "acme"
    assert (corrected.rows, corrected.sources) == (reading.rows, reading.sources)


def test_a_correction_clears_the_problem_on_its_own_field_only() -> None:
    reading = read(FIRST.replace("180,00", "18O,00").replace("30,00", "3O,00"))
    assert found(reading) == [("bad_value", "tax"), ("bad_value", "total")]
    corrected = apply_corrections(reading, {"total": "180.00"})
    assert found(corrected) == [("bad_value", "tax")]
    assert corrected.invoice.total == Decimal("180.00")


def test_a_line_amount_problem_is_cleared_by_its_line() -> None:
    reading = read(FIRST.replace("100,00", "1OO,00") + SECOND.replace(";50,00", ";5O,00"))
    corrected = apply_corrections(reading, {"line 2 amount": "50.00"})
    assert found(corrected) == [("bad_value", "line 1 amount")]


@pytest.mark.parametrize(
    ("field", "text", "message"),
    [
        ("number", "1.2E+11", "The invoice number was damaged, for example by a spreadsheet."),
        ("issued_on", "03/04/2026", "The invoice date is not a date written like 2026-04-03."),
        ("issued_on", "2026/04/03", "The invoice date is not a date written like 2026-04-03."),
        ("issued_on", "2026-02-30", "The invoice date is not a date we can read."),
        ("currency", "Euros", "The currency is not a currency code such as EUR."),
        ("total", "180,00", "The total is not an amount we can read safely."),
        ("total", "$180.00", "The total does not match the currency EUR."),
        ("line 2 amount", "fifty", "The amount on line 2 is not an amount we can read safely."),
    ],
)
def test_an_unreadable_correction_leaves_a_problem(field: str, text: str, message: str) -> None:
    corrected = apply_corrections(read(), {field: text})
    [problem] = corrected.problems
    assert (problem.code, problem.field, problem.message) == ("bad_value", field, message)
    assert text not in problem.message
    invoice = corrected.invoice
    values = {
        "number": invoice.number,
        "issued_on": invoice.issued_on,
        "currency": invoice.currency,
        "total": invoice.total,
        "line 2 amount": invoice.lines[1].amount,
    }
    assert values[field] is None


def test_an_unreadable_correction_replaces_the_old_problem() -> None:
    reading = read(FIRST.replace("180,00", "18O,00"))
    assert found(apply_corrections(reading, {"total": "x"})) == [("bad_value", "total")]


def test_amounts_are_read_in_the_corrected_currency_whatever_the_order() -> None:
    corrected = apply_corrections(read(), {"total": "$180.00", "currency": "USD"})
    assert corrected.problems == ()


@pytest.mark.parametrize("blank", ["", "  "])
@pytest.mark.parametrize(
    "field",
    ["number", "issued_on", "currency", "subtotal", "tax", "total"]
    + ["line 1 shipment", "line 1 amount"],
)
def test_a_blank_correction_means_missing(field: str, blank: str) -> None:
    assert reasons_after(apply_corrections(read(), {field: blank})) == [("missing_field", field)]


def test_a_blank_number_is_reported_as_the_reader_does() -> None:
    from_file = read(FIRST.replace("A-1", ""))
    for text in ("", " - "):
        assert apply_corrections(read(FIRST), {"number": text}).problems == from_file.problems


def test_bank_details_and_descriptions_may_be_blank() -> None:
    corrected = apply_corrections(read(), {"bank_account": " ", "line 1 description": ""})
    assert corrected.invoice.bank_account is None
    assert corrected.invoice.lines[0].description == ""
    assert reasons_after(corrected) == []


def test_a_blank_correction_clears_the_reading_problem() -> None:
    reading = read(FIRST.replace("180,00", "18O,00"))
    assert apply_corrections(reading, {"total": ""}).problems == ()


@pytest.mark.parametrize(
    "field",
    ["colour", "carrier_id", "lines", COLUMNS_SHIFTED, "amount"]
    + ["line 9 amount", "line 0 amount", "line 01 amount", "line 1 colour"],
)
def test_a_field_that_does_not_exist_is_refused(field: str) -> None:
    with pytest.raises(ValueError, match="This invoice has no field"):
        apply_corrections(read(), {"total": "180.00", field: "1"})


def test_after_shifted_columns_one_correction_names_every_other_missing_field() -> None:
    reading = read("A-1;03/04/2026;EUR;S1;100,00;100,00;20,00;120,00;NL01\n")
    assert reasons_after(reading) == [("bad_value", COLUMNS_SHIFTED)]
    corrected = apply_corrections(reading, {"total": "120.00"})
    assert reasons_after(corrected) == [
        ("bank_unread", "bank_account"),
        *(
            ("missing_field", field)
            for field in ("number", "issued_on", "currency", "subtotal", "tax")
            + ("line 1 shipment", "line 1 amount")
        ),
    ]


def test_a_problem_with_the_whole_file_stays() -> None:
    [reading] = read_csv(b"Wrong;Header\n1;2\n", "acme", MAP)
    assert apply_corrections(reading, {"total": "1.00"}).problems == reading.problems


def test_the_reading_passed_in_is_unchanged() -> None:
    reading = read(FIRST.replace("180,00", "18O,00") + SECOND)
    before = deepcopy(reading)
    apply_corrections(reading, {"total": "180.00", "line 1 amount": "7", "number": ""})
    assert reading == before


def test_no_corrections_change_nothing() -> None:
    for reading in (read(), read("A-1;too;few\n"), replace(read(), sources={})):
        assert apply_corrections(reading, {}) == reading
