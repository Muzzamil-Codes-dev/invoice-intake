"""What kind of file came in, and the text of each part of it."""

import io
from email.message import EmailMessage

import pytest
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas

from invoice_intake import document_text
from invoice_intake.csv_reader import Unreadable
from invoice_intake.document_text import kind_of, split


def pdf(*pages: list[str]) -> bytes:
    data = io.BytesIO()
    paper = canvas.Canvas(data, invariant=True)
    for lines in pages:
        for number, line in enumerate(lines):
            paper.drawString(50, 800 - 20 * number, line)
        paper.showPage()
    paper.save()
    return data.getvalue()


def email(body: str | None = None, html: str | None = None, **files: bytes) -> bytes:
    """Files are named by keyword, with __ for the dot."""
    message = EmailMessage()
    message["Subject"] = "Hello"
    if body is not None:
        message.set_content(body)
    if html is not None:
        message.set_content(html, subtype="html")
    for name, data in files.items():
        message.add_attachment(
            data, maintype="application", subtype="octet-stream", filename=name.replace("__", ".")
        )
    return message.as_bytes()


@pytest.mark.parametrize(
    ("data", "name", "kind"),
    [
        (b"No,Date\n", "a.csv", "csv"),
        (b"%PDF-1.4 ...", "a.pdf", "pdf"),
        (b"%PDF-1.4 ...", "renamed.csv", "pdf"),
        (b"not really", "a.PDF", "pdf"),
        (b"Subject: x\n\nhello", "a.EML", "email"),
        (b"", "a.csv", "csv"),
    ],
)
def test_kind(data: bytes, name: str, kind: str) -> None:
    assert kind_of(data, name) == kind


def test_a_csv_is_left_to_the_csv_reader() -> None:
    [part] = split(b"No,Date\n", "csv").parts
    assert (part.kind, part.data) == ("csv", b"No,Date\n")


def test_every_page_of_a_pdf_in_order() -> None:
    [part] = split(pdf(["Invoice HL-1", "Total 5.00"], ["Page two"]), "pdf").parts
    assert part.kind == "text"
    assert [line.strip() for line in part.lines] == ["Invoice HL-1", "Total 5.00", "Page two"]


def test_wide_gaps_close_and_columns_stay_columns() -> None:
    data = io.BytesIO()
    paper = canvas.Canvas(data)
    rows = [("Order date", "Invoice date"), ("01/05/2026", "12/05/2026"), ("", "Net 5.00")]
    for number, (left, right) in enumerate(rows):
        paper.drawString(50, 800 - 20 * number, left)
        paper.drawString(450, 800 - 20 * number, right)
    paper.drawString(50, 700, "A long sentence that runs on below the table, with no columns in it")
    paper.save()
    [part] = split(data.getvalue(), "pdf").parts
    first, second, third, sentence = part.lines
    assert first.index("Invoice") == second.index("12/05") == third.index("Net")
    assert len(first) < 30
    assert sentence.startswith("A long sentence")


def test_a_scan_has_no_text_and_says_so() -> None:
    [part] = split(pdf([]), "pdf").parts
    assert part.problem is not None and "scan" in part.problem


def test_a_locked_pdf_says_so() -> None:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf(["Invoice"]))))
    writer.encrypt("secret", algorithm="RC4-128")
    data = io.BytesIO()
    writer.write(data)
    [part] = split(data.getvalue(), "pdf").parts
    assert part.problem is not None and "password" in part.problem


@pytest.mark.parametrize("data", [b"%PDF-1.4 cut off", b"", b"hello"])
def test_a_damaged_pdf_cannot_be_read(data: bytes) -> None:
    with pytest.raises(Unreadable) as error:
        split(data, "pdf")
    assert error.value.code == "unreadable_file"


def test_a_very_long_document_goes_to_a_person(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(document_text, "LONGEST_TEXT", 10)
    [part] = split(pdf(["Much more than ten letters"]), "pdf").parts
    assert part.problem is not None and "long" in part.problem


def test_too_many_pages_go_to_a_person() -> None:
    [part] = split(pdf(*[["x"]] * 21), "pdf").parts
    assert part.problem is not None and "pages" in part.problem


def test_an_email_without_files_is_its_text() -> None:
    document = split(email("Invoice HL-1\nTotal 5.00\n"), "email")
    [part] = document.parts
    assert part.lines == ("Invoice HL-1", "Total 5.00")
    assert document.covering == ("Hello",)


def test_an_email_in_html_only() -> None:
    html = "<style>p{color:red}</style><table><tr><td>Total</td><td>5.00</td></tr></table><p>Bye"
    [part] = split(email(html=html), "email").parts
    text = " ".join(" ".join(part.lines).split())
    assert text == "Total 5.00 Bye"


def test_bold_words_keep_their_spaces() -> None:
    [part] = split(email(html="<p>Total <b>5.00</b> EUR, no HL-<i>1</i></p>"), "email").parts
    assert part.lines == ("Total 5.00 EUR, no HL-1",)


def test_the_page_a_person_sees_is_kept_when_we_read_the_plain_text() -> None:
    message = EmailMessage()
    message.set_content("Total 5.00")
    message.add_alternative("<p>Total 5.00</p><p>New bank</p>", subtype="html")
    document = split(message.as_bytes(), "email")
    assert document.parts[0].lines == ("Total 5.00",)
    assert document.covering == ("Total 5.00", "New bank")


def test_each_attached_file_is_a_part_and_the_text_is_kept_for_its_bank_details() -> None:
    data = email("Our bank details changed.", None, a__pdf=pdf(["One"]), b__csv=b"No,Date\n")
    document = split(data, "email")
    assert [part.kind for part in document.parts] == ["text", "csv"]
    assert document.covering == ("Hello", "Our bank details changed.")


def test_a_file_we_cannot_read_is_never_left_out() -> None:
    document = split(email("See attached", a__xlsx=b"PK", b__pdf=pdf(["One"])), "email")
    assert document.parts[0].problem is not None and "a.xlsx" in document.parts[0].problem
    assert document.parts[1].problem is None


def test_a_damaged_attachment_does_not_stop_the_others() -> None:
    document = split(email("Hi", a__pdf=b"%PDF-junk", b__pdf=pdf(["One"])), "email")
    assert document.parts[0].problem is not None and "a.pdf" in document.parts[0].problem
    assert document.parts[1].lines == ("One",)


def test_a_logo_in_the_signature_is_not_an_attachment() -> None:
    message = EmailMessage()
    message.set_content("Invoice HL-1")
    message.add_alternative('<p>Invoice HL-1<img src="cid:logo">', subtype="html")
    html = message.get_payload()[1]  # type: ignore[index]
    html.add_related(b"png", "image", "png", cid="<logo>")  # type: ignore[union-attr]
    [part] = split(message.as_bytes(), "email").parts
    assert part.lines == ("Invoice HL-1",)


def test_an_attached_picture_may_be_a_photo_of_an_invoice() -> None:
    message = EmailMessage()
    message.set_content("Invoice attached")
    message.add_attachment(b"png", maintype="image", subtype="png", filename="invoice.png")
    [part] = split(message.as_bytes(), "email").parts
    assert part.problem is not None and "invoice.png" in part.problem


def test_a_forwarded_email_is_opened_too() -> None:
    inner = EmailMessage()
    inner["Subject"] = "Invoice"
    inner.set_content("Please pay to a new bank")
    inner.add_attachment(
        pdf(["One"]), maintype="application", subtype="pdf", filename="invoice.pdf"
    )
    outer = EmailMessage()
    outer.set_content("See below")
    outer.add_attachment(inner)
    document = split(outer.as_bytes(), "email")
    assert [part.lines for part in document.parts] == [("One",)]
    assert document.covering == ("Invoice", "See below", "Please pay to a new bank")


def test_too_many_attachments_go_to_a_person() -> None:
    files = {f"f{number}__pdf": pdf(["One"]) for number in range(11)}
    [part] = split(email("Hi", None, **files), "email").parts
    assert part.problem is not None and "11" in part.problem


@pytest.mark.parametrize("data", [b"", email(" \n ")])
def test_an_email_with_nothing_in_it(data: bytes) -> None:
    with pytest.raises(Unreadable) as error:
        split(data, "email")
    assert error.value.code == "empty_file"


def test_wide_letters_and_digits_become_usual_ones() -> None:
    """Otherwise a bank account written in them would not be recognised."""
    wide = "".join(chr(ord(letter) + 0xFEE0) for letter in "GB00TEST00000000")
    assert "GB00TEST00000000" in " ".join(split(email(f"Pay to {wide}"), "email").parts[0].lines)
