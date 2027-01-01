"""What the reviewer got past the second version. Most of these need no fooled model."""

# ruff: noqa: F811 (pytest finds a fixture by the name of an argument)

import io
import time
from email.message import EmailMessage
from typing import Any

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, NameObject, NullObject
from reportlab.lib.utils import ImageReader

from invoice_intake import readings
from invoice_intake.answer import SavedAnswer
from invoice_intake.document_text import split
from invoice_intake.quoted import read_answer
from invoice_intake.store import Connection, StoredFile
from tests.test_attacks import charge, drawn, found, text
from tests.test_document_text import email, pdf
from tests.test_documents import ACCOUNT, NEW_ACCOUNT, Pretend, known, page, quoted, send  # noqa: F401
from tests.test_intake import HEADER, codes, ready, row  # noqa: F401


@pytest.mark.parametrize(
    "words",
    [
        *("CREDIT INVOICE", "CREDIT  NOTE", "Credit-note", "CREDITNOTE", "Credit memorandum"),
        *("C R E D I T  N O T E", "REFUND", "STORNORECHNUNG", "Rechnungskorrektur"),
        *("CANCELLED", "DRAFT", "PRO  FORMA", "Kontoauszug"),
    ],
)
def test_it_calls_itself_something_else(known: Connection, words: str) -> None:
    assert found(known, text(*page("INV-1", "A1", words))) & {"credit_note", "also_says"}
    beside = email(words, a__pdf=pdf(page("INV-2", "A2")))
    assert found(known, beside) & {"credit_note", "also_says"}


@pytest.mark.parametrize("words", ["Zahlungserinnerung", "2nd REMINDER"])
def test_a_reminder_is_no_invoice_but_can_bring_one(known: Connection, words: str) -> None:
    assert found(known, text(*page("INV-1", "A1", words))) == {"also_says"}
    assert found(known, email(words, a__pdf=pdf(page("INV-2", "A2")))) == {"loaded"}


def with_file(data: bytes, name: str, kind: str = "plain") -> bytes:
    message = EmailMessage()
    message["Subject"] = "Hello"
    message.set_content("See attached")
    message.add_attachment(pdf(page()), maintype="application", subtype="pdf", filename="a.pdf")
    message.add_attachment(data, maintype="text", subtype=kind, filename=name)
    return message.as_bytes()


@pytest.mark.parametrize("name", ["bank.txt", "bank.csv"])
@pytest.mark.parametrize("before", ["", "Dear customer\n"])
def test_a_bank_letter_as_a_text_file(known: Connection, name: str, before: str) -> None:
    data = with_file(f"{before}Our new bank is {NEW_ACCOUNT}".encode(), name)
    result = send(known, data, "a.eml", Pretend())
    assert [codes(document) for document in result.documents] == [["bank_changed"], ["not_read"]]


@pytest.mark.parametrize(
    ("number", "line"),
    [
        ("INV-12345678", "Our account is 12345678"),
        ("12345678", "Bank account for the invoice: 12345678"),
    ],
)
def test_an_invoice_number_never_explains_an_account(
    known: Connection, number: str, line: str
) -> None:
    assert found(known, text(*page(number, "A1", line))) == {"bank_unread"}
    assert found(known, email(line, a__pdf=pdf(page(number, "A2")))) == {"bank_unread"}


@pytest.mark.parametrize(
    "more",
    [
        ["Fuel surcharge 50.00", "To pay EUR 150.00"],
        ["Please pay 150.00"],
        ["Amount to be paid 150.00"],
        ["Total charges 150.00"],
        ["Invoice value 150.00"],
        ["Zahlbetrag 150,00"],
        ["Endbetrag 150,00"],
        ["Total 150"],
        ["To pay €150"],
        ["Total EUR 1 150.00"],
        ["Less 10% discount 10.00", "Endbetrag 90.00"],
    ],
)
def test_an_amount_that_is_not_in_the_answer(known: Connection, more: list[str]) -> None:
    assert found(known, text(*page("INV-1", "A1", *more))) == {"also_says"}


@pytest.mark.parametrize(
    "more", ["Distance 120.50 km", "VAT rate 20.00%", "Payment within 30 days", "Page 1 of 1"]
)
def test_numbers_that_are_no_amounts(known: Connection, more: str) -> None:
    assert found(known, text(*page("INV-1", "A1", more))) == {"loaded"}


def test_the_two_versions_of_an_email_differ(known: Connection) -> None:
    message = EmailMessage()
    message.set_content("\n".join(page()))
    html = "<p>" + "</p><p>".join(page()).replace("100.00", "900.00") + "</p>"
    message.add_alternative(html, subtype="html")
    assert found(known, message.as_bytes()) == {"also_says"}


def test_a_price_taken_from_a_line_without_a_shipment(known: Connection) -> None:
    lines = [
        "Invoice INV-1 of 1 June 2026",
        "A1 Leeds to Hull 150.00",
        "A2 York to Hull 50.00",
        "Agreed rate per load 100.00",
        "Net 200.00",
        "VAT 0.00",
        "Total EUR 200.00",
    ]
    total = quoted("200.00")
    prices = [charge("A1", "100.00"), charge("A2", "100.00")]
    got = found(known, text(*lines), lines=prices, subtotal=total, total=total)
    assert {"bad_value", "also_says"} <= got


@pytest.mark.parametrize(
    "more",
    [
        ["Date        Shipment   Amount", "30/05/2026  A1         100.00"],
        ["Delivery   Date 30 May 2026"],
        ["Due   date: 30 May 2026"],
        ["Delivery", "date: 30 May 2026"],
        ["Invoice for trip 7 on 30 May 2026"],
    ],
)
def test_the_date_of_something_else(known: Connection, more: list[str]) -> None:
    written = "30/05/2026" if "30/05/2026" in more[-1] else "30 May 2026"
    got = found(known, text(*page("INV-1", "A1", *more)), issued_on=quoted(written))
    assert got & {"bad_value", "also_says"}


@pytest.mark.parametrize(
    "lines",
    [
        ["New bank details", "Acme Freight Ltd", "12 High Street", "Hull", "12345678"],
        ["Please settle to 12345678"],
        ["Our account is 12O45O78"],
        ["Our account is ١٢٣٤٥٦٧٨"],
        ["Our account 12345.67 89012.34"],
        ["We have changed our bank. Call 0123 for it"],
        ["Unsere Bankverbindung hat sich geändert"],
    ],
)
def test_an_account_without_a_warning(known: Connection, lines: list[str]) -> None:
    assert found(known, text(*page("INV-1", "A1", *lines))) & {"bank_unread", "also_says"}
    beside = email("\n".join(lines), a__pdf=pdf(page("INV-2", "A2")))
    assert found(known, beside) & {"bank_unread", "also_says"}


def scan(paper: Any) -> None:
    paper.showPage()
    paper.drawString(50, 20, "Page 2 of 2")
    paper.drawImage(ImageReader(Image.new("RGB", (9, 9))), 0, 50, 500, 700)


def large_picture(paper: Any) -> None:
    paper.drawImage(ImageReader(Image.new("RGB", (9, 9))), 50, 100, 400, 300)


def drawing(paper: Any) -> None:
    paper.showPage()
    paper.line(10, 10, 300, 300)


@pytest.mark.parametrize("more", [scan, large_picture, drawing])
def test_a_part_of_a_pdf_that_we_cannot_read(known: Connection, more: Any) -> None:
    assert found(known, drawn(more), "a.pdf") == {"also_says"}


def test_a_small_logo_is_fine(known: Connection) -> None:
    def logo(paper: Any) -> None:
        paper.drawImage(ImageReader(Image.new("RGB", (9, 9))), 450, 780, 80, 40)

    assert found(known, drawn(logo), "a.pdf") == {"loaded"}


def rewritten(change: Any) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf(page()))))
    change(writer)
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


def test_a_file_inside_a_pdf(known: Connection) -> None:
    data = rewritten(lambda writer: writer.add_attachment("new-bank.pdf", pdf(["x"])))
    assert found(known, data, "a.pdf") == {"also_says"}


@pytest.mark.parametrize("value", [NullObject(), ArrayObject([NullObject()])])
def test_empty_comments_do_not_damage_a_pdf(known: Connection, value: Any) -> None:
    def change(writer: PdfWriter) -> None:
        writer.pages[0][NameObject("/Annots")] = value

    assert found(known, rewritten(change), "a.pdf") == {"loaded"}


def test_a_large_picture_shown_in_an_email_is_a_part() -> None:
    message = EmailMessage()
    message.set_content("Hi")
    message.add_alternative('<img src="cid:p1">', subtype="html")
    [_, html] = message.iter_parts()
    picture = b"x" * 50_000
    html.add_related(picture, "image", "png", cid="<p1>", filename="p.png", disposition="inline")
    message.add_attachment(pdf(page()), maintype="application", subtype="pdf", filename="a.pdf")
    parts = split(message.as_bytes(), "email").parts
    assert sorted(part.problem is None for part in parts) == [False, True]


@pytest.mark.parametrize(
    "line",
    [
        "Please find invoices INV-1 and INV-9 attached",
        "Load A9 Leeds to Hull EUR 100.00, please add this to the next payment run",
    ],
)
def test_an_email_names_something_that_is_not_attached(known: Connection, line: str) -> None:
    assert found(known, email(line, a__pdf=pdf(page()))) == {"also_says"}


def test_an_email_about_both_of_its_invoices(known: Connection) -> None:
    line = "Please find INV-1 for A1 (100.00) and INV-2 for A2, together 200.00"
    data = email(line, a__pdf=pdf(page()), b__pdf=pdf(page("INV-2", "A2")))
    assert found(known, data) == {"loaded"}


@pytest.mark.parametrize("line", ["Document no INV-2", "a2 York", "Load a2"])
def test_a_second_invoice_under_other_words(known: Connection, line: str) -> None:
    assert found(known, text(*page("INV-1", "A1", line))) == {"also_says"}


@pytest.mark.parametrize("total", ["100.00 usd", "100.00 zł", "¥100.00", "100.00 kr"])
def test_a_currency_written_in_another_way(known: Connection, total: str) -> None:
    data = text(*page()[:4], f"Total {total}", "4 EUR pallets")
    assert "also_says" in found(known, data, total=quoted("100.00"))


# The third round


@pytest.mark.parametrize(
    "more",
    [
        ["Fuel surcharge EUR50.00", "To pay EUR150.00"],
        ["Fuel surcharge of 50.00 to be added to this invoice"],
        ["150.00 to pay"],
        ["Fuel surcharge 1 000.00"],
        ["To pay 1 100.00"],
        ["Dieselzuschlag 50,- EUR"],
        ["Endbetrag 150.-"],
        ["Plus EUR 50 fuel surcharge"],
        ["Please pay EUR 150 in total"],
        ["150 EUR by bank"],
        ["To pay 150.0"],
    ],
)
def test_an_amount_in_any_spelling(known: Connection, more: list[str]) -> None:
    assert "also_says" in found(known, text(*page("INV-1", "A1", *more)))
    assert "also_says" in found(known, email("\n".join(more), a__pdf=pdf(page("INV-2", "A2"))))


def test_a_document_that_writes_its_dates_the_other_way_round() -> None:
    lines = ["Invoice INV-1", "Invoice date: 06/05/2026", "Due date: 06/30/2026", *page()[1:]]
    given = Pretend(issued_on=quoted("06/05/2026")).read("\n".join(page())).answer
    reading = read_answer(given, lines, "acme", "dmy")
    assert [item.code for item in reading.problems] == ["ambiguous_date"]


@pytest.mark.parametrize(
    "words",
    [
        *("CREDIT", "Freight credit", "Credit adjustment", "Credit for damaged goods"),
        *("We credit you as follows", "Kreditnote", "Return of overpayment"),
    ],
)
def test_any_kind_of_credit(known: Connection, words: str) -> None:
    assert found(known, text(*page("INV-1", "A1", words))) == {"credit_note"}


@pytest.mark.parametrize("words", ["Credit terms 30 days", "Credit card accepted", "Creditor 7"])
def test_credit_that_is_none(known: Connection, words: str) -> None:
    assert found(known, text(*page("INV-1", "A1", words))) == {"loaded"}


@pytest.mark.parametrize(
    "lines",
    [
        [f"Our usual IBAN {ACCOUNT}", "Our bank details have changed, see our letter"],
        ["Our bank details have changed, see our letter", f"IBAN {ACCOUNT}"],
        ["Our payment details have changed:", "Acme Ltd", "12 High Street", "Hull", "12345678"],
        ["Our payment details have changed, see our website"],
        ["Please pay to: customer 12345678"],
        ["Please pay to Reg 1234 12345678"],
        ["Account / Tel 01482 555010 12345678"],
        ["Please pay by mobile 07700 900123"],
        ["Betaling: Reg. 1234 5678901", "Bank"],
    ],
)
def test_words_that_do_not_excuse_an_account(known: Connection, lines: list[str]) -> None:
    assert found(known, text(*page("INV-1", "A1", *lines))) == {"bank_unread"}
    beside = email("\n".join(lines), a__pdf=pdf(page("INV-2", "A2")))
    assert found(known, beside) == {"bank_unread"}


def test_a_promise_never_to_change_the_bank(known: Connection) -> None:
    lines = page("INV-1", "A1", f"Pay to {ACCOUNT}", "We will never change our bank details")
    assert found(known, text(*lines)) == {"loaded"}


def test_a_page_of_shapes_with_a_page_number(known: Connection) -> None:
    def shapes(paper: Any) -> None:
        paper.showPage()
        paper.drawString(50, 20, "Page 2 of 2")
        for place in range(300):
            paper.bezier(place, 0, place, 9, 9, place, 20, 20)

    assert found(known, drawn(shapes), "a.pdf") == {"also_says"}


def test_a_wide_picture_of_one_line(known: Connection) -> None:
    def line(paper: Any) -> None:
        paper.drawImage(ImageReader(Image.new("RGB", (9, 9))), 50, 300, 350, 80)

    assert found(known, drawn(line), "a.pdf") == {"also_says"}


@pytest.mark.parametrize("name", ["a.csv", "a.eml"])
def test_a_note_about_a_bank_in_a_column_we_do_not_use(known: Connection, name: str) -> None:
    def data(number: str, shipment: str, note: str) -> bytes:
        rows = f"{HEADER.strip()},Note\n{row(number, shipment).strip()},{note}\n"
        content = rows.encode()
        return content if name == "a.csv" else email("Hi", b__csv=content)

    assert found(known, data("INV-1", "A1", "Thanks"), name) == {"loaded"}
    note = f"Our new bank is {NEW_ACCOUNT}"
    assert found(known, data("INV-2", "A2", note), name) == {"bank_unread"}


# Good invoices that stopped for nothing


def test_a_symbol_right_at_the_amount(known: Connection) -> None:
    lines = [line.replace("EUR ", "").replace("100.00", "€100.00") for line in page()]
    one = {"shipment": quoted("A1"), "description": None, "amount": quoted("€100.00")}
    amounts: dict[str, Any] = {
        "subtotal": quoted("100.00", "Net €100.00"),
        "tax": quoted("0.00", "VAT 0.00"),
        "total": quoted("€100.00", "Total €100.00"),
    }
    currency = quoted("€", "€100.00")
    assert found(known, text(*lines), lines=[one], currency=currency, **amounts) == {"loaded"}


@pytest.mark.parametrize(
    "more",
    [
        ["Please pay within 30 days", "Mobile 07700 900123"],
        ["Payment terms from 12 April 2026", "30 days net"],
        ["Please pay by bank transfer", "Company no. 01234567", "VAT reg no GB 123 4567 89"],
        ["Steuernummer 12/345/67890", "Bitte überweisen"],
        [f"IBAN {ACCOUNT}", "Company No. 07654321  VAT GB123456789", "PO 4500012345"],
        ["Questions when you pay?", "accounts@acme.test", "+44 1482 555 010"],
    ],
)
def test_numbers_that_say_what_they_are(known: Connection, more: list[str]) -> None:
    assert found(known, text(*page("INV-1", "A1", *more))) == {"loaded"}


def test_a_heading_above_an_address() -> None:
    answer = Pretend().read("\n".join(page())).answer
    lines = ["INVOICE", "12 Dock Road", *page()]
    assert read_answer(answer, lines, "acme", "dmy").problems == ()


def test_a_heading_over_numbered_rows() -> None:
    lines = [page()[0], "Pos  Sendung  Betrag", "1    A1       100.00", *page()[2:]]
    given = Pretend(lines=[charge("A1", "100.00")]).read("\n".join(page())).answer
    assert read_answer(given, lines, "acme", "dmy").problems == ()


def test_other_common_labels() -> None:
    lines = [
        "Invoice INV-1 of 1 June 2026",
        "A1 Leeds to Hull 100.00",
        "Total excl. VAT 100.00",
        "Total VAT 20.00",
        "Total incl. VAT EUR 120.00",
    ]
    change = {
        "subtotal": quoted("100.00", "Total excl. VAT 100.00"),
        "tax": quoted("20.00"),
        "total": quoted("120.00"),
    }
    answer = Pretend(**change).read("\n".join(lines)).answer
    assert read_answer(answer, lines, "acme", "dmy").problems == ()
    german = [
        line.replace("Total excl. VAT", "Summe netto")
        .replace("Total VAT", "zzgl. 20% MwSt.")
        .replace("Total incl. VAT", "Endbetrag")
        for line in lines
    ]
    change["subtotal"] = quoted("100.00", "Summe netto 100.00")
    answer = Pretend(**change).read("\n".join(german)).answer
    assert read_answer(answer, german, "acme", "dmy").problems == ()


# Speed


def test_a_long_email_around_an_invoice_is_quick() -> None:
    body = "a  " * 18_000 + "\n" + "1  " * 18_000
    data = email(body, a__pdf=pdf(page()))
    answer = Pretend().read("\n".join(page())).answer
    file = StoredFile(1, "a.eml", "acme", None, 1, data, "email", [SavedAnswer("x", answer)])
    start = time.monotonic()
    readings.read(file, True)
    assert time.monotonic() - start < 3
