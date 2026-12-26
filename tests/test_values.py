from datetime import date
from decimal import Decimal

import pytest

from invoice_intake.values import (
    BadValue,
    DateOrder,
    DecimalMark,
    number_key,
    parse_date,
    parse_money,
    parse_number,
    symbol_disagrees,
)


@pytest.mark.parametrize(
    ("text", "mark", "expected"),
    [
        ("1,234.50", ".", "1234.50"),
        ("1.234,50", ",", "1234.50"),
        ("1234.5", ".", "1234.50"),
        ("€ 12", ".", "12"),
        ("12,00 €", ",", "12"),
        ("(12.00)", ".", "-12"),
        ("12.00-", ".", "-12"),
        ("-12.00", ".", "-12"),
        ("-€12.00", ".", "-12"),
        ("999999999999.99", ".", "999999999999.99"),
    ],
)
def test_money_is_read_exactly(text: str, mark: DecimalMark, expected: str) -> None:
    assert parse_money(text, mark) == Decimal(expected)


@pytest.mark.parametrize(
    "text",
    ["", " ", "NaN", "1e5", "1.234", "12,34", "1,2345.00", "(-12.00)", "-12-", "abc", "1 2", "٣"],
)
def test_money_that_could_be_misread_is_refused(text: str) -> None:
    with pytest.raises(BadValue) as error:
        parse_money(text, ".")
    assert error.value.code == "bad_value"


def test_an_amount_too_large_for_the_database_is_refused() -> None:
    with pytest.raises(BadValue, match="too large"):
        parse_money("1000000000000.00", ".")


def test_a_symbol_that_contradicts_the_currency_is_noticed() -> None:
    assert symbol_disagrees("$12.00", "EUR")
    assert not symbol_disagrees("$12.00", "USD")
    assert not symbol_disagrees("$12.00", "CAD")
    assert not symbol_disagrees("12.00", "EUR")


@pytest.mark.parametrize(
    ("text", "order", "expected"),
    [
        ("03/04/2026", "dmy", date(2026, 4, 3)),
        ("03/04/2026", "mdy", date(2026, 3, 4)),
        ("3.4.2026", "dmy", date(2026, 4, 3)),
        ("25/04/2026", None, date(2026, 4, 25)),
        ("04/25/2026", None, date(2026, 4, 25)),
        ("04/04/2026", None, date(2026, 4, 4)),
        ("2026-04-03", "ymd", date(2026, 4, 3)),
        ("2026-04-03", "dmy", date(2026, 4, 3)),
        ("2026-04-03", None, date(2026, 4, 3)),
    ],
)
def test_dates(text: str, order: DateOrder, expected: date) -> None:
    assert parse_date(text, order) == expected


@pytest.mark.parametrize(
    ("text", "order", "code"),
    [
        ("03/04/2026", None, "ambiguous_date"),
        ("31/02/2026", "dmy", "bad_value"),
        ("31/02/2026", None, "bad_value"),
        ("04/25/2026", "dmy", "bad_value"),
        ("03/04/2026", "ymd", "bad_value"),
        ("03/04/26", "dmy", "bad_value"),
        ("03/04-2026", "dmy", "bad_value"),
        ("", "dmy", "bad_value"),
        ("soon", "dmy", "bad_value"),
        ("01/06/0026", "dmy", "bad_value"),
        ("01/06/1926", None, "bad_value"),
    ],
)
def test_dates_that_are_refused(text: str, order: DateOrder, code: str) -> None:
    with pytest.raises(BadValue) as error:
        parse_date(text, order)
    assert error.value.code == code


def test_invoice_numbers_ignore_case_and_punctuation_but_not_zeros() -> None:
    assert number_key("INV-001") == number_key("inv 0.0/1") == "INV001"
    assert number_key("INV-001") != number_key("INV1")
    assert number_key(" - ") == ""


@pytest.mark.parametrize("text", ["INV-001", "000123", "#123", "12E05", "2026/0412", "RE 7", "Ä-1"])
def test_ordinary_invoice_numbers(text: str) -> None:
    assert parse_number(text) == text


@pytest.mark.parametrize(
    "text",
    ["1.23457E+12", "1,2E+7", "#N/A", "#REF!", "\u200b", "INV\u200b1", "A\x1b[2J", "9" * 101],
)
def test_numbers_damaged_by_a_spreadsheet_or_hiding_something(text: str) -> None:
    with pytest.raises(BadValue) as error:
        parse_number(text)
    assert error.value.code == "bad_value"


def test_messages_never_repeat_what_was_in_the_cell() -> None:
    for parse in (lambda: parse_money("GB00 TEST", "."), lambda: parse_date("GB00 TEST", "dmy")):
        with pytest.raises(BadValue) as error:
            parse()
        assert "GB00" not in error.value.message
