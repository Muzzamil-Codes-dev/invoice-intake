"""What is believed of an answer, and what is not."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from invoice_intake.answer import Answer
from invoice_intake.model import Reading
from invoice_intake.quoted import read_answer
from invoice_intake.values import DateOrder

LINES = [
    "Harbour Line Haulage",
    "Invoice No: HL-05012        Invoice date: 12/04/2026",
    "Your order: PO-7781         Due date: 30/05/2026",
    "Shipment      Description                  Amount",
    "NF-20004      Leeds to Hull, 4 pallets     1,234.50",
    "NF-20009      Dover to Kent                   65.50",
    "                            Subtotal       1,300.00",
    "                            VAT              260.00",
    "                            Total GBP      1,560.00",
    "Pay to GB00 TEST 0000 0000 0001",
]


def quoted(value: str, quote: str | None = None) -> dict[str, str]:
    return {"value": value, "quote": quote or value}


def answer(**changes: Any) -> Answer:
    good: dict[str, Any] = {
        "invoice_count": 1,
        "number": quoted("HL-05012", "Invoice No: HL-05012"),
        "issued_on": quoted("12/04/2026", "Invoice date: 12/04/2026"),
        "currency": quoted("GBP", "Total GBP"),
        "lines": [
            line("NF-20004", "Leeds to Hull, 4 pallets", "1,234.50"),
            line("NF-20009", "Dover to Kent", "65.50"),
        ],
        "subtotal": quoted("1,300.00", "Subtotal 1,300.00"),
        "tax": quoted("260.00", "VAT 260.00"),
        "total": quoted("1,560.00", "Total GBP 1,560.00"),
        "bank_account": quoted("GB00 TEST 0000 0000 0001"),
    }
    return Answer.model_validate(good | changes)


def line(shipment: str, description: str, amount: str) -> dict[str, Any]:
    return {
        "shipment": quoted(shipment),
        "description": quoted(description),
        "amount": quoted(amount),
    }


def read(
    changed: Answer | None = None, lines: list[str] = LINES, order: DateOrder = "dmy"
) -> Reading:
    return read_answer(changed or answer(), lines, "harbour-line", order)


def swapped(old: str, new: str) -> list[str]:
    assert any(old in text for text in LINES)
    return [text.replace(old, new) for text in LINES]


def problems(reading: Reading) -> list[tuple[str, str | None]]:
    return [(item.code, item.field) for item in reading.problems]


def test_a_right_answer() -> None:
    reading = read()
    invoice = reading.invoice
    assert reading.problems == ()
    assert (invoice.number, invoice.issued_on) == ("HL-05012", date(2026, 4, 12))
    assert (invoice.currency, invoice.total) == ("GBP", Decimal("1560.00"))
    assert [item.amount for item in invoice.lines] == [Decimal("1234.50"), Decimal("65.50")]
    assert invoice.lines[0].description == "Leeds to Hull, 4 pallets"
    assert reading.sent_banks == ("GB00 TEST 0000 0000 0001",)


def test_each_value_points_at_its_line() -> None:
    reading = read()
    assert reading.sources["number"] == (2, 1)
    assert reading.sources["line 2 amount"] == (6, 1)
    assert reading.sources["bank_account"] == (10, 1)
    assert reading.rows[1].cells == (LINES[1],)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("total", quoted("9,999.00")),  # invented
        ("total", quoted("1,560.00", "Grand total 1,560.00")),  # the quote is invented
        ("total", quoted("1,560.00", "VAT 260.00")),  # the value is not in the quote
        ("total", quoted("560.00", "1,560.00")),  # part of a longer amount
        ("total", quoted("1,300.00", "Subtotal 1,300.00")),  # named something else
        ("number", quoted("05012", "HL-05012")),  # part of a longer number
        ("number", quoted("HL-050", "HL-05012")),
        ("number", quoted("PO-7781", "Your order: PO-7781")),
        ("number", quoted("PO-7781")),  # also if the quote leaves the label out
        ("issued_on", quoted("30/05/2026", "30/05/2026")),
        ("currency", quoted("EUR")),
        ("bank_account", quoted("GB00 TEST 9999 9999 9999")),
    ],
)
def test_a_value_that_is_not_believed(field: str, value: dict[str, str]) -> None:
    reading = read(answer(**{field: value}))
    assert ("bad_value", field) in problems(reading)
    assert getattr(reading.invoice, field) is None


@pytest.mark.parametrize("written", ["-1,560.00", "- 1,560.00", "(1,560.00)", "1,560.00-"])
def test_a_minus_cannot_be_left_out(written: str) -> None:
    reading = read(answer(total=quoted("1,560.00")), swapped("1,560.00", written))
    assert reading.invoice.total is None


def test_a_credit_keeps_its_minus() -> None:
    reading = read(answer(total=quoted("-1,560.00")), swapped("1,560.00", "-1,560.00"))
    assert reading.invoice.total == Decimal("-1560.00")


def test_a_space_between_thousands_is_not_half_an_amount() -> None:
    reading = read(answer(total=quoted("560.00")), swapped("1,560.00", "1 560.00"))
    assert reading.invoice.total is None


@pytest.mark.parametrize(
    ("label", "believed"),
    [
        ("Tax invoice number", True),
        ("Rechnung Nr.", True),
        ("No.", False),
        ("Customer number", False),
        ("Invoice for order", False),
    ],
)
def test_the_words_in_front_of_an_invoice_number(label: str, believed: bool) -> None:
    reading = read(answer(number=quoted("HL-05012")), swapped("Invoice No:", label))
    assert (reading.invoice.number is not None) is believed


@pytest.mark.parametrize(
    ("written", "order", "expected"),
    [
        ("3 April 2026", None, date(2026, 4, 3)),
        ("April 3rd, 2026", None, date(2026, 4, 3)),
        ("03. Sept 2026", None, date(2026, 9, 3)),
        ("2026-04-03", None, date(2026, 4, 3)),
        ("03/04/2026", "dmy", date(2026, 4, 3)),
        ("03/04/2026", "mdy", date(2026, 3, 4)),
        ("03/04/2026", None, None),
        ("31 April 2026", None, None),
        ("3 April 26", None, None),
    ],
)
def test_dates(written: str, order: DateOrder, expected: date | None) -> None:
    lines = [line.replace("30/05/2026", "2026-05-30") for line in swapped("12/04/2026", written)]
    reading = read(answer(issued_on=quoted(written)), lines, order)
    assert reading.invoice.issued_on == expected
    assert bool(reading.problems) is (expected is None)


def test_amounts_with_a_decimal_comma() -> None:
    def turned(text: str) -> str:
        return text.translate(str.maketrans(",.", ".,"))

    lines = [turned(text) if "00" in text or "50" in text else text for text in LINES]
    changed = answer(
        lines=[
            line("NF-20004", "Leeds to Hull", "1.234,50"),
            line("NF-20009", "Dover to Kent", "65,50"),
        ],
        subtotal=quoted("1.300,00"),
        tax=quoted("260,00"),
        total=quoted("1.560,00"),
        issued_on=quoted("12/04/2026"),
    )
    lines = [text.replace("Leeds to Hull. 4", "Leeds to Hull, 4") for text in lines]
    assert read(changed, lines).invoice.total == Decimal("1560.00")


def test_amounts_that_could_be_read_two_ways() -> None:
    lines = ["Invoice 7", "NF-1 Trip 1.234", "Net 1.234", "VAT 0", "Total 1.234 EUR"]
    changed = answer(
        number=quoted("7"),
        issued_on=None,
        currency=quoted("EUR"),
        lines=[line("NF-1", "Trip", "1.234")],
        subtotal=quoted("1.234", "Net 1.234"),
        tax=quoted("0"),
        total=quoted("1.234", "Total 1.234"),
        bank_account=None,
    )
    reading = read(changed, lines)
    assert reading.invoice.total is None
    assert ("bad_value", "total") in problems(reading)


def test_a_dollar_sign_alone_is_not_a_currency() -> None:
    reading = read(answer(currency=quoted("$")), swapped("GBP", "$"))
    assert ("bad_value", "currency") in problems(reading)
    reading = read(answer(currency=quoted("£")), swapped("GBP", "£"))
    assert reading.invoice.currency == "GBP"


@pytest.mark.parametrize(
    "changes", [{"lines": []}, {"invoice_count": 0}, {"invoice_count": 2}, {"invoice_count": -1}]
)
def test_not_exactly_one_invoice(changes: dict[str, Any]) -> None:
    reading = read(answer(**changes))
    assert problems(reading) == [("not_read", None)]
    assert reading.invoice.lines == ()


def test_bank_details_the_model_overlooked_are_found_anyway() -> None:
    reading = read(answer(bank_account=None))
    assert reading.invoice.bank_account == "GB00 TEST 0000 0000 0001"
    assert reading.sources["bank_account"] == (10, 1)


def test_a_second_account_is_not_overlooked() -> None:
    reading = read(lines=[*LINES, "From June use GB00 TEST 9999 9999 9999"])
    assert "GB00 TEST 9999 9999 9999" in reading.sent_banks


def test_an_account_in_a_form_we_do_not_know() -> None:
    lines = [*LINES, "New account number 12345678, sort code 10-20-30"]
    assert ("bank_unread", "bank_account") in problems(read(lines=lines))


def test_what_is_missing_is_left_to_the_checks() -> None:
    reading = read(answer(tax=None))
    assert problems(reading) == [("also_says", None)]
    assert "260.00" in reading.problems[0].message  # the model left it out, code did not
    assert reading.invoice.tax is None


def test_a_shipment_is_not_an_invoice_number() -> None:
    reading = read(answer(number=quoted("NF-20004")))
    assert ("bad_value", "number") in problems(reading)


@pytest.mark.parametrize("part", ["description", "amount"])
def test_a_value_from_the_line_of_another_shipment(part: str) -> None:
    good = answer().model_dump()["lines"]
    good[0][part], good[1][part] = good[1][part], good[0][part]
    found = problems(read(answer(lines=good)))
    assert found[:2] == [("bad_value", f"line 1 {part}"), ("bad_value", f"line 2 {part}")]


def test_a_description_below_its_shipment_is_fine() -> None:
    lines = swapped(
        "NF-20009      Dover to Kent                   65.50",
        "NF-20009                                      65.50",
    )
    lines.insert(6, "              Dover to Kent")
    assert read(lines=lines).problems == ()


def test_a_shipment_that_is_on_no_line() -> None:
    reading = read(lines=[*LINES, "NF-20010      Hull to York                    10.00"])
    assert problems(reading) == [("also_says", None)] * 2  # the shipment and its amount
    assert "NF-20010" in reading.problems[0].message


ABOVE = [
    "Invoice No     Invoice date     Your order     Due date",
    "HL-05012       12/04/2026       PO-7781        30/05/2026",
    *LINES[3:],
]


def test_labels_above_their_values() -> None:
    changes = {"number": quoted("HL-05012"), "issued_on": quoted("12/04/2026")}
    assert read(answer(**changes), ABOVE).problems == ()
    wrong = {"number": quoted("PO-7781"), "issued_on": quoted("30/05/2026")}
    found = problems(read(answer(**wrong), ABOVE))
    assert found == [("bad_value", "number"), ("bad_value", "issued_on")]


def test_a_symbol_of_another_currency() -> None:
    reading = read(
        answer(total=quoted("$1,560.00", "Total GBP $1,560.00")), swapped("1,560.00", "$1,560.00")
    )
    assert problems(reading) == [("bad_value", "total"), ("also_says", None)]


def test_amounts_with_two_kinds_of_decimal_mark() -> None:
    reading = read(
        answer(tax=quoted("260,00", "VAT 260,00")), swapped("          260.00", "          260,00")
    )
    assert ("bad_value", "total") in problems(reading)
    assert reading.invoice.total is None


def test_two_accounts_when_the_model_named_none() -> None:
    lines = [*LINES, "or to GB00 TEST 0000 0000 0009"]
    reading = read(answer(bank_account=None), lines)
    assert reading.invoice.bank_account is None
    assert len(reading.sent_banks) == 2


def test_too_many_lines() -> None:
    many = [line("NF-20004", "Leeds to Hull, 4 pallets", "1,234.50")] * 201
    assert problems(read(answer(lines=many))) == [("not_read", None)]
