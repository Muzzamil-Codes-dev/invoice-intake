"""What a reviewer got past an earlier version. Each of these loaded an invoice, or lost one.

The model in these tests is fooled, or right about a document that says more than the invoice.
"""

# ruff: noqa: F811 (pytest finds a fixture by the name of an argument)

import base64
import io
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from invoice_intake import review
from invoice_intake.answer import Answer, AnswerLine
from invoice_intake.api import create_app
from invoice_intake.bank_lines import find_accounts, has_other_account
from invoice_intake.document_text import split
from invoice_intake.quoted import read_answer
from invoice_intake.reader import RecordedReader, Reply
from invoice_intake.store import Connection, Store
from tests.conftest import TEST_URL
from tests.test_document_text import email, pdf
from tests.test_documents import (  # noqa: F401
    ACCOUNT,
    NEW_ACCOUNT,
    Pretend,
    known,
    only_id,
    page,
    quoted,
    send,
)
from tests.test_intake import TODAY, codes, ready  # noqa: F401

NEW_BANK = f"Our new bank is {NEW_ACCOUNT}"


def text(*lines: str) -> bytes:
    return email("\n".join(lines))


def charge(shipment: str, amount: str) -> dict[str, Any]:
    return {"shipment": quoted(shipment), "description": None, "amount": quoted(amount)}


def found(conn: Connection, data: bytes, name: str = "a.eml", **changes: Any) -> set[str]:
    """The reasons of every document in the file, and "loaded" for one that got through."""
    result = send(conn, data, name, Pretend(**changes))
    return {
        code for document in result.documents for code in (codes(document) or [document.outcome])
    }


# Bank details


@pytest.mark.parametrize(
    "lines",
    [
        ["IBAN: GB00  TEST  9999  9999  9999"],
        ["IBAN: GB00.TEST.9999.9999.9999"],
        ["New IBAN GB00/TEST/9999/9999/9999"],
        ["New IBAN GB00–TEST–9999–9999–9999"],  # noqa: RUF001
        ["Transfer: GB00-TEST-9999-9999-9999"],
        ["New IBAN GB00\u200bTEST\u200b9999\u200b9999\u200b9999"],
        ["Pay G\u041200 TEST 9999 9999 9999"],  # a Cyrillic letter
        ["IBANGB00TEST999999999999"],
        ["Please pay GB00 TEST 9999", "9999 9999"],
        ["New IBAN", "GB00", "TEST", "9999", "9999", "9999"],
        ["Please note our new bank details:", "Name: Acme Freight Ltd", "No. 12345678"],
        ["12345678", "is our new account"],
        ["New account 1234-56-78"],
        ["New account 12.34.56.78"],
        ["Please transfer to 12345678 from now on"],
        ["Neue Kto. 12345678 BLZ 10020030"],
    ],
)
def test_a_new_account_in_any_form(known: Connection, lines: list[str]) -> None:
    assert found(known, text(*page("INV-1", "A1", *lines))) <= {"bank_changed", "bank_unread"}
    covering = email("\n".join(lines), a__pdf=pdf(page("INV-2", "A2")))
    assert found(known, covering) <= {"bank_changed", "bank_unread"}


@pytest.mark.parametrize("number", ["12345678", "3456"])
def test_an_invoice_number_does_not_explain_an_account(
    known: Connection,
    number: str,
) -> None:
    data = text(*page(number, "A1", "Our new account: 12345678"))
    assert found(known, data) == {"bank_unread"}


def test_an_old_account_does_not_hide_a_longer_new_one(known: Connection) -> None:
    known.execute("UPDATE carriers SET bank_account = '12345678'")
    data = text(*page("INV-1", "A1", "Old account 12345678", "New account 1234567899"))
    assert found(known, data, bank_account=quoted("12345678")) == {"bank_unread"}


def test_our_own_sort_code_and_account_are_not_new() -> None:
    lines = [
        "Invoice HL-1",
        "IBAN GB00 TEST 1020 3012 3456 78",
        "Sort code 10-20-30 Account 12345678",
    ]
    assert not has_other_account(lines, [account for account, _ in find_accounts(lines)])


@pytest.mark.parametrize("more", [[NEW_BANK], [f"Old bank {ACCOUNT}", NEW_BANK]])
def test_sent_again_with_a_new_account(known: Connection, more: list[str]) -> None:
    assert found(known, pdf(page()), "a.pdf") == {"loaded"}
    assert "bank_changed" in found(known, email("\n".join(more), a__pdf=pdf(page())))
    assert "bank_changed" in found(known, text(*page("INV-1", "A1", *more)))


def test_sent_again_with_the_usual_account(known: Connection) -> None:
    assert found(known, pdf(page()), "a.pdf") == {"loaded"}
    assert found(known, email(f"Pay to {ACCOUNT}", a__pdf=pdf(page()))) == {"duplicate"}


def test_a_letter_about_a_new_bank_beside_the_invoice(known: Connection) -> None:
    class Honest(Pretend):
        def read(self, text: str) -> Reply:
            reply = super().read(text)
            count = 1 if text.startswith("Invoice") else 0
            return Reply(reply.answer.model_copy(update={"invoice_count": count}))

    data = email("Hello", a__pdf=pdf(["Dear customer", NEW_BANK]), b__pdf=pdf(page()))
    result = send(known, data, "a.eml", Honest())
    assert [codes(document) for document in result.documents] == [["not_read"], ["bank_changed"]]
    letter, _ = Store(known).document_ids(result.file_id)
    assert NEW_BANK in str(review.look(known, letter, TODAY).rows)


def test_an_invoice_number_of_digits_is_fine_where_it_is_called_that(
    known: Connection,
) -> None:
    lines = page("2026/8650", "A1", f"Pay to {ACCOUNT}")
    assert found(known, text(*lines)) == {"loaded"}


# What the document says


@pytest.mark.parametrize("words", ["CREDIT NOTE", "Credit memo", "Gutschrift"])
def test_a_credit_note_is_not_a_charge(known: Connection, words: str) -> None:
    assert "credit_note" in found(known, text(*page("INV-1", "A1", words)))


@pytest.mark.parametrize("words", ["This is a pro forma", "This is not an invoice", "Mahnung"])
def test_it_says_it_is_something_else(known: Connection, words: str) -> None:
    assert found(known, text(*page("INV-1", "A1", words))) == {"also_says"}


@pytest.mark.parametrize(
    "written",
    [
        "\u2013100.00",
        "(EUR 100.00)",
        "-EUR 100.00",
        "-€ 100.00",
        "100.00 cr",
        "100.00 EUR CR",
        "1'100.00",
        "1\u2019100.00",
        "1 100.00",
    ],
)
def test_a_part_of_an_amount(known: Connection, written: str) -> None:
    lines = [line.replace("100.00", written) for line in page()]
    assert "bad_value" in found(known, text(*lines, "EUR"), lines=[charge("A1", "100.00")])


def test_the_front_of_an_amount(known: Connection) -> None:
    lines = [line.replace("100.00", "100 000.00") for line in page()]
    hundred = quoted("100")
    data, lines_ = text(*lines), [charge("A1", "100")]
    assert "bad_value" in found(known, data, lines=lines_, subtotal=hundred, total=hundred)


def test_cents_written_above_the_line(known: Connection) -> None:
    html = "<p>" + "</p><p>".join(page()).replace("100.00", "1<sup>00.00</sup>") + "</p>"
    assert "loaded" not in found(known, email(html=html))


def test_a_total_that_leaves_out_a_surcharge(known: Connection) -> None:
    lines = page()
    lines[2:] = ["Fuel surcharge 50.00", "Net 150.00", "VAT 0.00", "Total EUR 150.00"]
    hundred = quoted("100.00", "Hull 100.00")
    assert "bad_value" in found(known, text(*lines), subtotal=hundred, total=hundred)


def test_tax_taken_from_another_line(known: Connection) -> None:
    lines = [*page()[:3], "VAT 20.00", "Discount 0.00", "Total EUR 120.00"]
    data = text(*lines)
    assert "bad_value" in found(known, data, tax=quoted("0.00"), total=quoted("100.00"))


@pytest.mark.parametrize("total", ["$100.00", "USD 100.00"])
def test_another_currency_beside_the_amounts(known: Connection, total: str) -> None:
    lines = [*page()[:4], f"Total {total}", "4 EUR pallets"]
    assert "also_says" in found(known, text(*lines), total=quoted("100.00"))


@pytest.mark.parametrize("label", ["Delivery note", "Booking", "Reference", "Load", "No."])
def test_a_number_that_is_called_something_else(
    known: Connection,
    label: str,
) -> None:
    line = f"{label} DN-55"
    data = text(*page("INV-1", "A1", line))
    assert "bad_value" in found(known, data, number=quoted("DN-55", line))


@pytest.mark.parametrize(
    "label", ["Loaded", "Printed", "Contract of", "Arrived", "Loading date", "Invoice received"]
)
def test_a_date_that_is_called_something_else(known: Connection, label: str) -> None:
    line = f"{label} 30 May 2026"
    data = text(*page("INV-1", "A1", line))
    assert "bad_value" in found(known, data, issued_on=quoted("30 May 2026", line))


@pytest.mark.parametrize(
    ("written", "taken"),
    [
        ("INV\u20131", "1"),
        ("INV 2026 001", "2026"),
        ("INV 2026 001", "001"),
        ("INV-1\u00b2", "INV-12"),
    ],
)
def test_a_part_of_an_invoice_number(known: Connection, written: str, taken: str) -> None:
    lines = [f"Invoice {written} of 1 June 2026", *page()[1:]]
    assert "bad_value" in found(known, text(*lines), number=quoted(taken))


@pytest.mark.parametrize("shipment", ["A2", "A10"])
def test_a_second_invoice_in_the_document(known: Connection, shipment: str) -> None:
    lines = [*page("INV-1", "A1"), *page("INV-2", shipment)]
    assert found(known, text(*lines)) == {"also_says"}


def test_a_second_invoice_in_the_email(known: Connection) -> None:
    data = email("\n".join(page("INV-9", "A9")), a__pdf=pdf(page()))
    assert found(known, data) == {"also_says"}


def test_what_it_also_says_can_be_accepted_with_a_note(known: Connection) -> None:
    data = text(*page("INV-1", "A1", "Replaces A2 which was cancelled"))
    document_id = only_id(known, send(known, data, "a.eml", Pretend()))
    reasons = review.look(known, document_id, TODAY).reasons
    accepted = [{"code": r.code, "field": r.field or "", "message": r.message} for r in reasons]
    assert not review.load_reviewed(known, document_id, {}, [], "", TODAY).saved
    assert review.load_reviewed(known, document_id, {}, accepted, "A2 never ran", TODAY).saved


# Emails and PDFs that are built in an unusual way

HEAD = b"From: a@b.test\nSubject: x\nMIME-Version: 1.0\n"


def mixed(kind: str, *parts: bytes, name: str = "one") -> bytes:
    start = f'Content-Type: multipart/{kind}; boundary="{name}"\n\n'.encode()
    edge = f"--{name}".encode()
    return start + b"".join(edge + b"\n" + part + b"\n" for part in parts) + edge + b"--\n"


def words(content: str, kind: str = "plain", charset: str = "utf-8") -> bytes:
    return f"Content-Type: text/{kind}; charset={charset}\n\n{content}\n".encode()


def attached(
    data: bytes, name: str = "a.pdf", kind: str = "application/pdf", how: str = "attachment"
) -> bytes:
    head = f'Content-Type: {kind}; name="{name}"\nContent-Disposition: {how}; filename="{name}"\n'
    more = "Content-ID: <pic>\nContent-Transfer-Encoding: base64\n\n"
    return (head + more).encode() + base64.encodebytes(data)


BODY = "\n".join(page())
OTHER = attached(pdf(page("INV-2", "A2")))


@pytest.mark.parametrize(
    "data",
    [
        mixed("alternative", words("Hello"), mixed("mixed", words("x", "html"), OTHER, name="two")),
        mixed("alternative", words("Hello"), OTHER),
        mixed("alternative", words("Hi"), mixed("related", words("x", "html"), OTHER, name="two")),
    ],
)
def test_an_attachment_beside_a_version_of_the_text(data: bytes) -> None:
    [part] = split(HEAD + data, "email").parts
    assert "INV-2" in part.lines[0]


@pytest.mark.parametrize(
    "data",
    [
        HEAD
        + mixed(
            "mixed",
            mixed("alternative", words("Hi"), words("Hi", "html"), name="two"),
            words(NEW_BANK),
            attached(pdf(page())),
        ),
        f"Subject: New bank {NEW_ACCOUNT}\n".encode()
        + mixed("mixed", words("Hi"), attached(pdf(page()))),
        HEAD
        + mixed(
            "mixed",
            words("Hi"),
            attached(pdf(page())),
            b"Content-Type: message/rfc822\n\n" + HEAD + words(NEW_BANK),
        ),
    ],
)
def test_a_new_bank_anywhere_in_an_email(known: Connection, data: bytes) -> None:
    assert found(known, data) == {"bank_changed"}


def test_an_email_that_is_packed_so_that_we_cannot_open_it(
    known: Connection,
) -> None:
    packed = b"Content-Type: message/rfc822\nContent-Transfer-Encoding: base64\n\n"
    packed += base64.encodebytes(HEAD + words(NEW_BANK))
    data = HEAD + mixed("mixed", words("Hi"), attached(pdf(page())), packed)
    assert "not_read" in found(known, data)


@pytest.mark.parametrize("how", ["attachment", "inline"])
def test_a_scan_that_pretends_to_be_a_logo(how: str) -> None:
    scan = attached(b"png", "scan.png", "image/png", how)
    parts = split(HEAD + mixed("mixed", words("Hi"), OTHER, scan), "email").parts
    assert len(parts) == 2 and parts[1].problem is not None and "scan.png" in parts[1].problem


def test_an_email_that_is_only_a_picture() -> None:
    picture = attached(b"png", "scan.png", "image/png", "inline")
    data = HEAD + mixed("related", words('<img src="cid:pic">', "html"), picture)
    [part] = split(data, "email").parts
    assert part.problem is not None and "picture" in part.problem


def test_empty_plain_text_beside_a_page() -> None:
    html = "<p>" + "</p><p>".join(page()) + "</p>"
    [part] = split(HEAD + mixed("alternative", words(" "), words(html, "html")), "email").parts
    assert part.lines == tuple(page())


def drawn(more: Any) -> bytes:
    data = io.BytesIO()
    paper = canvas.Canvas(data, invariant=True)
    for number, line in enumerate(page()):
        paper.drawString(50, 800 - 20 * number, line)
    more(paper)
    paper.save()
    return data.getvalue()


def test_an_account_typed_into_a_form(known: Connection) -> None:
    data = drawn(lambda paper: paper.acroForm.textfield(name="b", value=NEW_BANK, x=50, y=300))
    assert found(known, data, "a.pdf") == {"bank_changed"}


def test_an_account_with_each_group_in_a_box(known: Connection) -> None:
    def boxes(paper: Any) -> None:
        for place, group in enumerate(["IBAN", *NEW_ACCOUNT.split()]):
            paper.drawString(50 + 60 * place, 400, group)

    assert found(known, drawn(boxes), "a.pdf") == {"bank_changed"}


def test_a_page_that_is_a_picture(known: Connection) -> None:
    def picture(paper: Any) -> None:
        paper.showPage()
        paper.drawImage(ImageReader(Image.new("RGB", (9, 9))), 0, 0, 500, 700)

    assert found(known, drawn(picture), "a.pdf") == {"also_says"}


def test_a_pdf_that_is_only_locked_against_changes() -> None:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf(page()))))
    writer.encrypt("", "owner", algorithm="RC4-128")
    data = io.BytesIO()
    writer.write(data)
    assert split(data.getvalue(), "pdf").parts[0].lines == tuple(page())


# Files that should not stop the app


def deep() -> bytes:
    data = words(BODY)
    for level in range(1000):
        data = mixed("mixed", data, name=f"b{level}x")
    return HEAD + data


NO_NAME = (
    b"Content-Type: application/x\n"
    b"Content-Disposition: attachment; filename*=utf-8''a%00.docx\n\nabc"
)


@pytest.mark.parametrize(
    "data",
    [
        HEAD + mixed("mixed", words("hi"), NO_NAME),
        HEAD + words("x \\ud800", charset="unicode_escape"),
        HEAD + words("x \\ud800", charset="raw_unicode_escape"),
        HEAD + words("x +2AA-", charset="utf-7"),
        HEAD + words("x", charset="nope"),
        deep(),
    ],
)
def test_a_strange_email_is_kept_for_a_person(known: Connection, data: bytes) -> None:
    app = create_app(TEST_URL, reader=RecordedReader())
    with TestClient(app, base_url="http://127.0.0.1") as page_:
        sent = page_.post("/api/files", params={"carrier": "acme", "name": "a.eml"}, content=data)
    assert sent.status_code == 200, sent.text
    assert {item["outcome"] for item in sent.json()["documents"]} == {"needs_person"}


def test_letters_in_an_answer_that_postgres_refuses(known: Connection) -> None:
    assert found(known, text(*page()), number=quoted("INV\0-1")) == {"loaded"}


def test_a_document_that_repeats_a_value_thousands_of_times() -> None:
    right = Pretend().read(BODY).answer
    lines = [AnswerLine.model_validate(charge("A2", "1"))] * 20
    lines.append(AnswerLine.model_validate(charge("A1", "1")))
    answer: Answer = right.model_copy(update={"lines": lines})
    start = time.monotonic()
    read_answer(answer, ["A1 " + "1 " * 14_000, "A2"], "acme", "dmy")
    assert time.monotonic() - start < 3
