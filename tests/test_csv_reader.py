from datetime import date
from decimal import Decimal

import pytest

from invoice_intake.csv_reader import ColumnMap, Unreadable, read_csv, read_header
from invoice_intake.model import Reading

COLUMNS = {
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
}
PLAIN = ColumnMap(COLUMNS, date_order="dmy", decimal_mark=".", delimiter=",", encoding="utf-8")
HEADER = "Inv No,Date,Cur,Shipment,Details,Amount,Net,VAT,Gross,IBAN\n"
ROW_A = "A-1,03/04/2026,EUR,S1,Freight,100.00,100.00,20.00,120.00,NL01\n"
ROW_B = "B-1,04/04/2026,EUR,S2,Freight,50.00,50.00,10.00,60.00,NL01\n"


def read(text: str, column_map: ColumnMap = PLAIN) -> list[Reading]:
    return read_csv(text.encode(column_map.encoding), "acme", column_map)


def codes(reading: Reading) -> list[str]:
    return [problem.code for problem in reading.problems]


def test_two_invoices_in_file_order() -> None:
    second_line = "B-1,,,S3,Fuel,5.00,,,,\n"
    first, second = read(HEADER + ROW_B + ROW_A + second_line)
    assert (first.invoice.number, second.invoice.number) == ("B-1", "A-1")
    assert [line.shipment_ref for line in first.invoice.lines] == ["S2", "S3"]
    assert first.problems == second.problems == ()
    a = second.invoice
    assert (a.carrier_id, a.issued_on, a.currency) == ("acme", date(2026, 4, 3), "EUR")
    assert (a.subtotal, a.tax, a.total) == (Decimal("100"), Decimal("20"), Decimal("120"))
    assert (a.lines[0].amount, a.lines[0].description) == (Decimal("100"), "Freight")
    assert a.bank_account == "NL01"


def test_numbers_written_differently_are_one_invoice() -> None:
    assert len(read(HEADER + ROW_A + ROW_A.replace("A-1", "a1"))) == 1


def test_a_utf8_mark_at_the_start_is_ignored() -> None:
    data = b"\xef\xbb\xbf" + (HEADER + ROW_A).encode()
    assert read_csv(data, "acme", PLAIN)[0].problems == ()


def test_windows_text_semicolons_and_quoted_delimiters() -> None:
    column_map = ColumnMap(COLUMNS, "dmy", ",", ";", "cp1252")
    row = 'A-1;03/04/2026;EUR;S1;"Köln; express";"1.100,50";1.100,50;0,00;1.100,50;NL01\n'
    [reading] = read(HEADER.replace(",", ";") + row, column_map)
    assert reading.problems == ()
    assert reading.invoice.lines[0].description == "Köln; express"
    assert reading.invoice.total == Decimal("1100.50")


def test_quoted_commas() -> None:
    [reading] = read(HEADER + ROW_A.replace("Freight", '"Freight, urgent"'))
    assert reading.invoice.lines[0].description == "Freight, urgent"


def test_blank_rows_are_skipped() -> None:
    assert len(read(HEADER + "\n" + ROW_A + ",,,,,,,,,\n \n" + ROW_B)) == 2


def test_one_bad_amount_spoils_only_its_own_invoice() -> None:
    bad, good = read(HEADER + ROW_A.replace("100.00,20.00", "1OO.00,20.00") + ROW_B)
    assert codes(bad) == ["bad_value"]
    assert bad.invoice.subtotal is None
    assert good.problems == ()


def test_an_amount_too_large_is_a_bad_value() -> None:
    [reading] = read(HEADER + ROW_A.replace("120.00", "9999999999999.00"))
    assert codes(reading) == ["bad_value"]


def test_a_dollar_sign_on_a_euro_invoice_is_a_bad_value() -> None:
    [reading] = read(HEADER + ROW_A.replace("120.00", "$120.00"))
    assert codes(reading) == ["bad_value"]


def test_a_currency_that_is_not_a_code_is_a_bad_value() -> None:
    [reading] = read(HEADER + ROW_A.replace("EUR", "Euros"))
    assert codes(reading) == ["bad_value"]


def test_rows_without_a_number_are_kept_as_their_own_documents() -> None:
    row = ROW_A.replace("A-1", "")
    readings = read(HEADER + row + ROW_B + row)
    assert len(readings) == 3
    assert [codes(reading) for reading in readings] == [["missing_field"], [], ["missing_field"]]
    assert readings[0].problems[0].field == "number"


def test_a_total_row_at_the_bottom_never_looks_like_a_good_invoice() -> None:
    for total_row in (",,,,,150.00,150.00,30.00,180.00,\n", "Total,,,,,,,,180.00,\n"):
        readings = read(HEADER + ROW_A + ROW_B + total_row)
        assert len(readings) == 3
        assert readings[2].invoice.issued_on is None


def test_a_missing_mapped_column_stops_the_whole_file() -> None:
    [reading] = read(HEADER.replace("Gross", "Sum") + ROW_A + ROW_B)
    assert codes(reading) == ["no_column_map"]
    assert "Gross" in reading.problems[0].message


def test_a_mapped_column_that_appears_twice_stops_the_whole_file() -> None:
    [reading] = read(HEADER.replace("\n", ",amount\n") + ROW_A.replace("\n", ",7.00\n"))
    assert codes(reading) == ["no_column_map"]
    assert "more than once" in reading.problems[0].message


def test_totals_that_differ_between_rows_of_one_invoice() -> None:
    [reading] = read(HEADER + ROW_A + ROW_A.replace("120.00", "121.00"))
    assert codes(reading) == ["bad_value"]
    assert reading.problems[0].field == "total"
    assert reading.invoice.total is None


def test_a_conflict_in_bank_details_never_repeats_them() -> None:
    [reading] = read(HEADER + ROW_A + ROW_A.replace("NL01", "XX99"))
    assert codes(reading) == ["bad_value"]
    assert "XX99" not in reading.problems[0].message
    assert "NL01" not in reading.problems[0].message


def test_an_unquoted_comma_that_shifts_the_columns_is_noticed() -> None:
    bad, good = read(HEADER + ROW_A.replace("100.00", "1,100.00", 1) + ROW_B)
    assert codes(bad) == ["bad_value"]
    assert bad.invoice.lines[0].amount is None
    assert good.problems == ()


@pytest.mark.parametrize("data", [b"", b"  \n", HEADER.encode(), (HEADER + ",,,\n").encode()])
def test_files_with_nothing_in_them(data: bytes) -> None:
    with pytest.raises(Unreadable) as error:
        read_csv(data, "acme", PLAIN)
    assert error.value.code == "empty_file"


@pytest.mark.parametrize("encoding", ["utf-8", "cp1252"])
def test_a_picture_named_csv_is_unreadable(encoding: str) -> None:
    picture = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
    column_map = ColumnMap(COLUMNS, "dmy", ".", ",", encoding)
    with pytest.raises(Unreadable) as error:
        read_csv(picture, "acme", column_map)
    assert error.value.code == "unreadable_file"


def test_a_quote_that_never_closes_does_not_swallow_the_rest_of_the_file() -> None:
    with pytest.raises(Unreadable) as error:
        read(HEADER + ROW_A.replace("Freight", '"Freight') + ROW_B)
    assert error.value.code == "unreadable_file"


def test_stray_quotes_cannot_hide_the_invoices_between_them() -> None:
    header = HEADER.replace("\n", ",Notes\n")
    rows = [
        ROW_A.replace("\n", ',"call us\n'),
        ROW_B.replace("\n", ",\n"),
        ROW_B.replace("B-1", "C-1").replace("\n", ',pallet 40"\n'),
    ]
    with pytest.raises(Unreadable) as error:
        read(header + "".join(rows))
    assert error.value.code == "unreadable_file"


def test_utf8_text_from_a_carrier_saved_as_windows_is_not_garbled() -> None:
    column_map = ColumnMap(COLUMNS, "dmy", ".", ",", "cp1252")
    data = (HEADER + ROW_A.replace("Freight", "München")).encode("utf-8")
    [reading] = read_csv(data, "acme", column_map)
    assert codes(reading) == ["no_column_map"]


def test_a_row_with_a_cell_missing_is_not_read_one_column_along() -> None:
    bad, good = read(HEADER + ROW_A.replace("20.00,", "", 1) + ROW_B)
    assert codes(bad) == ["bad_value"]
    assert "NL01" not in bad.problems[0].message
    assert bad.invoice.total is None
    assert good.problems == ()


def test_a_damaged_invoice_number() -> None:
    [reading] = read(HEADER + ROW_A.replace("A-1", "1.23457E+12"))
    assert codes(reading) == ["bad_value"]
    assert reading.invoice.number is None


def test_a_bad_value_says_where_it_is() -> None:
    [reading] = read(HEADER + ROW_A.replace("100.00,100.00", "1OO.00,x"))
    assert [problem.message for problem in reading.problems] == [
        "The amount on line 1 is not an amount we can read safely.",
        "The subtotal is not an amount we can read safely.",
    ]


def test_each_value_says_which_row_and_column_it_came_from() -> None:
    b_without_total = ROW_B.replace("60.00", "")
    second_b_row = "B-1,,,S3,Fuel,5.00,,,60.00,\n"
    first, second = read(HEADER + b_without_total + "\n" + ROW_A + second_b_row)
    assert [row.number for row in first.rows] == [2, 5]
    assert first.rows[1].cells[3] == "S3"
    assert [row.number for row in second.rows] == [4]
    # The header is row 1 and the first column is column 1, as in a spreadsheet.
    assert first.sources["number"] == (2, 1)
    assert first.sources["total"] == (5, 9)
    assert first.sources["line 2 amount"] == (5, 6)
    assert first.sources["line 2 shipment"] == (5, 4)
    assert second.sources["line 1 description"] == (4, 5)


def test_a_blank_cell_still_has_a_place_but_a_missing_column_does_not() -> None:
    columns = {field: name for field, name in COLUMNS.items() if field != "bank_account"}
    column_map = ColumnMap(columns, "dmy", ".", ",", "utf-8")
    [reading] = read(HEADER + ROW_A.replace("20.00,", ",", 1), column_map)
    assert reading.invoice.tax is None
    assert reading.sources["tax"] == (2, 8)
    assert "bank_account" not in reading.sources


def test_a_row_with_shifted_columns_has_no_places() -> None:
    [reading] = read(HEADER + ROW_A.replace("20.00,", "", 1))
    assert reading.sources == {}


def test_no_value_of_a_shifted_row_is_trusted_not_even_its_number() -> None:
    [reading] = read(HEADER + "extra," + ROW_A.replace("A-1", "NEW-ACCOUNT-5"))
    assert [problem.field for problem in reading.problems] == ["columns"]
    assert reading.invoice.number is None

    # Also when another row has the same number, because one of the two is wrong.
    [reading] = read(HEADER + ROW_A + ROW_A.replace("20.00,", "", 1))
    assert reading.invoice.number is None
    assert reading.invoice.total == Decimal("120.00")


WITH_NOTES = HEADER.replace("\n", ",Notes\n")  # a last column that nobody uses


@pytest.mark.parametrize(
    "row",
    [
        "," + ROW_A.replace("\n", ",\n"),
        ROW_A.replace(",EUR", ",,EUR").replace("\n", ",\n"),
        # Everything that is left can be read, but a line always has an amount.
        ROW_A.replace("Freight,", ",").replace(",S1", ",XX99,S1").replace("\n", ",\n"),
    ],
)
def test_a_shift_that_ends_in_a_blank_column_is_noticed(row: str) -> None:
    [reading] = read(WITH_NOTES + row)
    assert [problem.field for problem in reading.problems] == ["columns"]
    assert reading.problems[0].message == (
        "Line 1 has a value that cannot be read or is in the wrong column."
    )
    assert reading.invoice.lines[0].shipment_ref is None


def test_values_after_the_last_column_are_named_as_too_many() -> None:
    [reading] = read(HEADER + ROW_A.replace("\n", ",more\n"))
    message = "Line 1 has more values than the file has columns."
    assert [problem.message for problem in reading.problems] == [message]


def test_a_comma_at_the_end_of_a_good_row_does_no_harm() -> None:
    second_line = "A-1,,,S3,Fuel,5.00,,,,,\n"
    [reading] = read(HEADER + ROW_A.replace("\n", ",\n") + second_line)
    assert reading.problems == ()
    either_way = ColumnMap(COLUMNS, None, ".", ",", "utf-8")
    [reading] = read(HEADER + ROW_A.replace("\n", ",\n"), either_way)
    assert codes(reading) == ["ambiguous_date"]


def test_the_header_as_written() -> None:
    assert read_header((HEADER + ROW_A).encode(), PLAIN) == HEADER.strip().split(",")


def test_windows_text_from_a_carrier_saved_as_utf8_can_be_put_right_by_a_person() -> None:
    data = (HEADER + ROW_A.replace("Freight", "München")).encode("cp1252")
    [reading] = read_csv(data, "acme", PLAIN)
    assert codes(reading) == ["no_column_map"]
