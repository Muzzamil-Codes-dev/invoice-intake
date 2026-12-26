import json
from pathlib import Path
from typing import Any

import pytest

from invoice_intake.csv_reader import ColumnMap, Unreadable, read_csv
from invoice_intake.layout import DELIMITERS, ENCODINGS, NAMES, Suggestion, plain, suggest

EVALUATION = Path(__file__).parent.parent / "evaluation"
HEADER = ["Invoice No", "Date", "Currency", "Shipment", "Amount", "Net", "VAT", "Total"]
ROW = ["A-1", "25/04/2026", "EUR", "S1", "100.00", "100.00", "20.00", "120.00"]


def file_of(*rows: list[str], delimiter: str = ",") -> bytes:
    return "".join(delimiter.join(row) + "\n" for row in rows).encode()


def with_header(*names: str) -> Suggestion:
    """A file with these columns and one row that says nothing about its layout."""
    return suggest(file_of(list(names), ["x"] * len(names)))


def with_dates(*dates: str) -> Suggestion:
    return suggest(file_of(HEADER, *[[ROW[0], text, *ROW[2:]] for text in dates]))


def with_totals(*totals: str) -> Suggestion:
    """The other amounts have no decimals, so only the totals can prove anything."""
    rows = [[*ROW[:4], "100", "100", "20", text] for text in totals]
    return suggest(file_of(HEADER, *rows, delimiter=";"))


def saved_map(folder: str, carrier_id: str) -> dict[str, Any]:
    reference = json.loads((EVALUATION / folder / "reference.json").read_text("utf-8"))
    [found] = [item for item in reference["carriers"] if item["id"] == carrier_id]
    column_map: dict[str, Any] = found["column_map"]
    return column_map


@pytest.mark.parametrize(
    ("folder", "name", "carrier_id"),
    [
        ("data", "01-harbour-line.csv", "harbour-line"),
        ("data", "02-nordwind-spedition.csv", "nordwind-spedition"),
        ("data", "03-prairie-haul.csv", "prairie-haul"),
        ("data", "05-prairie-haul.csv", "prairie-haul"),
        ("handmade", "1-lost-leading-zeros.csv", "moorgate-freight"),
        ("handmade", "2-total-row.csv", "atlas-linehaul"),
        ("handmade", "3-two-currencies.csv", "atlas-linehaul"),
        ("handmade", "4-same-number-other-carrier.csv", "zuercher-transport"),
        ("handmade", "5-orders-in-the-text.csv", "moorgate-freight"),
    ],
)
def test_the_saved_layouts_are_found_from_the_files_alone(
    folder: str, name: str, carrier_id: str
) -> None:
    data = (EVALUATION / folder / name).read_bytes()
    found, saved = suggest(data), saved_map(folder, carrier_id)
    assert found.map.columns == saved["columns"]
    assert found.map.decimal_mark == saved["decimal_mark"]
    assert found.map.delimiter == saved["delimiter"]
    # A UTF-8 mark at the start is always skipped, so both names read the same file.
    assert found.map.encoding == saved["encoding"].removesuffix("-sig")

    # Nobody told us Nordwind's order, so the saved map leaves it open. This file has 25.05.2026,
    # which proves it. The other files without a proof are the ones a person has to settle.
    proven = {"02-nordwind-spedition.csv": "dmy"}
    without_proof = {
        "03-prairie-haul.csv",  # only 06/11/2026
        "1-lost-leading-zeros.csv",
        "4-same-number-other-carrier.csv",
        "5-orders-in-the-text.csv",
    }
    if name in without_proof:
        assert (found.map.date_order, found.unsure) == (None, ("date_order",))
    else:
        assert found.map.date_order == proven.get(name, saved["date_order"])
        assert found.unsure == ()


def test_a_file_can_be_read_with_its_suggested_map() -> None:
    data = (EVALUATION / "data" / "02-nordwind-spedition.csv").read_bytes()
    readings = read_csv(data, "nordwind-spedition", suggest(data).map)
    assert len(readings) >= 3
    assert all(reading.problems == () for reading in readings)


def test_header_and_first_five_rows_are_shown() -> None:
    short, long = ["A-0"], [*ROW, "", "extra"]
    found = suggest(file_of([f" {name} " for name in HEADER], short, long, *[ROW] * 5))
    assert found.header == HEADER
    assert found.sample_rows == [["A-0"] + [""] * 7, ROW, ROW, ROW, ROW]


@pytest.mark.parametrize("delimiter", DELIMITERS)
def test_each_delimiter_is_recognised(delimiter: str) -> None:
    found = suggest(file_of(HEADER, ROW, delimiter=delimiter))
    assert (found.map.delimiter, found.header) == (delimiter, HEADER)


def test_the_delimiter_that_gives_even_rows_wins() -> None:
    data = b"Total, net;VAT, 20%;Date\n1,00;2,00;x\n1,50;2;x\n3;4;x, y, z\n"
    assert suggest(data).map.delimiter == ";"


def test_encodings() -> None:
    text = "Währung;Gesamt\nEUR;1,50\n"
    for encoding in ENCODINGS:
        found = suggest(text.encode(encoding))
        assert (found.map.encoding, found.header[0]) == (encoding, "Währung")
    assert suggest(text.encode("utf-8-sig")).map.columns["currency"] == "Währung"


def test_a_forced_delimiter_or_encoding_wins() -> None:
    data = "Währung;Gesamt\nEUR;1,50\n".encode()
    assert suggest(data, delimiter="|").header == ["Währung;Gesamt"]
    forced = suggest(data, encoding="cp1252")
    assert (forced.map.encoding, forced.header[0]) == ("cp1252", "WÃ¤hrung")
    with pytest.raises(Unreadable):
        suggest("Währung;Gesamt\nEUR;1,50\n".encode("cp1252"), encoding="utf-8")


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "empty_file"),
        (b"\n \n", "empty_file"),
        (file_of(HEADER), "empty_file"),
        (file_of(HEADER, [""] * 8, delimiter=";"), "empty_file"),
        (b"\x89PNG\r\n\x1a\n\0\0", "unreadable_file"),
        (file_of(HEADER, ['"A-1', *ROW[1:]]), "unreadable_file"),
        (file_of(HEADER, ROW, ["A-2", '"x\ny"', *ROW[2:]]), "unreadable_file"),
    ],
)
def test_empty_and_damaged_files_are_refused(data: bytes, code: str) -> None:
    with pytest.raises(Unreadable) as refused:
        suggest(data)
    assert refused.value.code == code


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("07-harbour-line.csv", "unreadable_file"),
        ("12-prairie-haul.csv", "empty_file"),
        ("20-nordwind-spedition.csv", "unreadable_file"),
        ("23-nordwind-spedition.csv", "empty_file"),
    ],
)
def test_the_damaged_files_in_the_test_set_are_refused(name: str, code: str) -> None:
    with pytest.raises(Unreadable) as refused:
        suggest((EVALUATION / "data" / name).read_bytes())
    assert refused.value.code == code


def test_a_file_with_one_column_leaves_everything_to_the_person() -> None:
    found = suggest(b"Hello\nthere\n")
    assert found.map.columns == {}
    assert set(NAMES) - set(found.unsure) == {"description", "bank_account"}
    assert found.unsure[-2:] == ("date_order", "decimal_mark")


def test_names_are_compared_without_case_punctuation_or_accents() -> None:
    found = with_header("INVOICE_NO.", "währung", "Vat (EUR)", "InvoiceDate", "Omschrijving")
    assert found.map.columns == {
        "number": "INVOICE_NO.",
        "issued_on": "InvoiceDate",
        "currency": "währung",
        "description": "Omschrijving",
        "tax": "Vat (EUR)",
    }


def test_dutch_names() -> None:
    names = ["Factuurnummer", "Factuurdatum", "Valuta", "Zending", "Omschrijving", "Bedrag"]
    names += ["Subtotaal", "BTW", "Totaal", "Rekeningnummer"]
    fields = ["number", "issued_on", "currency", "shipment_ref", "description", "amount"]
    fields += ["subtotal", "tax", "total", "bank_account"]
    assert with_header(*names).map.columns == dict(zip(fields, names, strict=True))


def test_two_columns_that_could_be_the_total_are_left_to_the_person() -> None:
    for names in (("Total", "Grand Total"), ("Total", "TOTAL"), ("Total EUR", "Gross GBP")):
        found = with_header("Invoice No", *names)
        assert "total" not in found.map.columns
        assert "total" in found.unsure


def test_an_optional_field_is_unsure_only_when_two_columns_fit() -> None:
    assert "bank_account" not in with_header("Total", "Date").unsure
    assert "bank_account" in with_header("IBAN", "Bank").unsure


def test_an_exact_name_beats_a_partial_one() -> None:
    found = with_header("Total EUR", "Total")
    assert found.map.columns == {"total": "Total"}


def test_similar_names_with_another_meaning_are_not_used() -> None:
    names = ["Due Date", "VAT Number", "VAT Rate", "Total Weight", "Net Weight", "Customer No"]
    assert with_header(*names).map.columns == {}


def test_no_name_belongs_to_two_fields() -> None:
    names = [plain(name) for names in NAMES.values() for name in set(map(plain, names))]
    assert len(names) == len(set(names))


@pytest.mark.parametrize(
    ("dates", "order"),
    [
        (["2026-04-03"], "ymd"),
        (["2026/04/25", "", "2026/04/03"], "ymd"),
        (["03/04/2026", "25/04/2026"], "dmy"),
        (["03/04/2026", "04/25/2026"], "mdy"),
        (["2026-04-03", "25/04/2026"], "dmy"),
    ],
)
def test_a_proven_date_order(dates: list[str], order: str) -> None:
    found = with_dates(*dates)
    assert found.map.date_order == order
    assert "date_order" not in found.unsure


@pytest.mark.parametrize(
    "dates",
    [
        ["03/04/2026", "04/04/2026"],
        ["25/04/2026", "04/25/2026"],
        ["2026-04-03", "03/04/2026"],
        ["25/04/26"],
        ["soon", ""],
    ],
)
def test_an_open_date_order_is_left_to_the_person(dates: list[str]) -> None:
    found = with_dates(*dates)
    assert found.map.date_order is None
    assert found.unsure == ("date_order",)


@pytest.mark.parametrize(
    ("totals", "mark"),
    [
        (["120.00"], "."),
        (["1,234.50", "1,234"], "."),
        (["1,234,567"], "."),
        (["1.234", "120,5"], ","),
        (["1.234.567"], ","),
        (["-12,00 €"], ","),
    ],
)
def test_a_proven_decimal_mark(totals: list[str], mark: str) -> None:
    found = with_totals(*totals)
    assert found.map.decimal_mark == mark
    assert found.unsure == ()


@pytest.mark.parametrize(
    "totals", [["1.234"], ["1,234"], ["(1.234)"], ["120"], ["1.50", "1,50"], ["free"], [""]]
)
def test_an_open_decimal_mark_is_left_to_the_person(totals: list[str]) -> None:
    found = with_totals(*totals)
    assert found.map.decimal_mark == "."
    assert found.unsure == ("decimal_mark",)


def test_rows_with_shifted_columns_prove_nothing() -> None:
    shifted = ["A-2", "x", "25/04/2026", "EUR", "S1", "100", "100", "20", "1,50"]
    open_row = ["A-1", "03/04/2026", "EUR", "S1", "100", "100", "20", "120"]
    found = suggest(file_of(HEADER, open_row, shifted, shifted[1:-1], delimiter=";"))
    assert found.unsure == ("date_order", "decimal_mark")


def test_the_map_is_a_column_map() -> None:
    assert suggest(file_of(HEADER, ROW)).map == ColumnMap(
        columns={
            "number": "Invoice No",
            "issued_on": "Date",
            "currency": "Currency",
            "shipment_ref": "Shipment",
            "amount": "Amount",
            "subtotal": "Net",
            "tax": "VAT",
            "total": "Total",
        },
        date_order="dmy",
        decimal_mark=".",
        delimiter=",",
        encoding="utf-8",
    )
