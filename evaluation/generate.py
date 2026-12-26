"""Writes invented carrier invoices with known answers.

Each document is built correct first. A mistake is then planted in it on purpose, and the
reason codes are written down at the same moment. Nothing here comes from the app, so a
mistake in the app cannot also hide in the labels.
"""

import argparse
import csv
import io
import json
import random
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

TODAY = date(2026, 6, 15)
FIRST_INVOICE_DAY = date(2026, 4, 1)
CENT = Decimal("0.01")

Row = dict[str, str]  # our field name to the text in that cell


@dataclass(frozen=True)
class Carrier:
    id: str
    name: str
    bank_account: str
    currency: str
    tax_rate: Decimal
    number_style: str
    date_style: str
    date_order: str | None
    decimal_mark: str
    thousands_mark: str
    delimiter: str
    encoding: str
    columns: dict[str, str]
    descriptions: list[str]


HARBOUR = Carrier(
    id="harbour-line",
    name="Harbour Line Haulage",
    bank_account="GB00 TEST 0000 0000 0001",
    currency="GBP",
    tax_rate=Decimal("0.20"),
    number_style="HL-{:05d}",
    date_style="%d/%m/%Y",
    date_order="dmy",
    decimal_mark=".",
    thousands_mark=",",
    delimiter=",",
    encoding="utf-8",
    columns={
        "number": "Invoice No",
        "issued_on": "Invoice Date",
        "currency": "Currency",
        "shipment_ref": "Shipment",
        "description": "Description",
        "amount": "Line Amount",
        "subtotal": "Net",
        "tax": "VAT",
        "total": "Gross",
        "bank_account": "Pay To",
    },
    descriptions=["Leeds to Hull, 4 pallets", "Dover to Kent, part load", "Felixstowe container"],
)
NORDWIND = Carrier(
    id="nordwind-spedition",
    name="Nordwind Spedition",
    bank_account="DE00 TEST 0000 0000 0002",
    currency="EUR",
    tax_rate=Decimal("0.19"),
    number_style="2026/{:04d}",
    date_style="%d.%m.%Y",
    date_order=None,
    decimal_mark=",",
    thousands_mark=".",
    delimiter=";",
    encoding="cp1252",
    columns={
        "bank_account": "Bankverbindung",
        "number": "Rechnungsnr.",
        "issued_on": "Datum",
        "shipment_ref": "Sendung",
        "description": "Leistung",
        "amount": "Betrag",
        "subtotal": "Zwischensumme",
        "tax": "MwSt",
        "total": "Gesamt",
        "currency": "Währung",
    },
    descriptions=["München nach Köln", "Lübeck nach Kiel; Kühlware", "Teilladung Düsseldorf"],
)
PRAIRIE = Carrier(
    id="prairie-haul",
    name="Prairie Haul Trucking",
    bank_account="TEST-ACCT-000003",
    currency="USD",
    tax_rate=Decimal("0.00"),
    number_style="PH{:06d}",
    date_style="%m/%d/%Y",
    date_order="mdy",
    decimal_mark=".",
    thousands_mark="",
    delimiter="\t",
    encoding="utf-8-sig",
    columns={
        "shipment_ref": "LOAD_REF",
        "description": "LANE",
        "amount": "LINE_AMT",
        "number": "BILL_NBR",
        "issued_on": "BILL_DT",
        "currency": "CUR",
        "subtotal": "SUB_AMT",
        "tax": "TAX_AMT",
        "total": "TOTAL_DUE",
        "bank_account": "REMIT_ACCT",
    },
    descriptions=["Omaha to Tulsa", 'Fargo to Boise, 53" trailer', "Wichita drop and hook"],
)
CARRIERS = [HARBOUR, NORDWIND, PRAIRIE]


@dataclass(frozen=True)
class Shipment:
    ref: str
    carrier_id: str
    agreed_price: Decimal
    currency: str


@dataclass(frozen=True)
class Line:
    shipment_ref: str
    description: str
    amount: Decimal


@dataclass(frozen=True)
class Invoice:
    number: str
    issued_on: date
    currency: str
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    bank_account: str | None
    lines: list[Line]


@dataclass(frozen=True)
class Document:
    """The rows as the carrier wrote them, and what should happen to them."""

    rows: list[Row]
    outcome: str
    codes: list[str] = field(default_factory=list)
    invoice: Invoice | None = None  # the true values, for documents that should load


class Batch:
    """Everything made so far. All chance comes from one seeded source."""

    def __init__(self, seed: int) -> None:
        self.random = random.Random(seed)
        self.shipments: list[Shipment] = []
        self.files: dict[str, bytes] = {}
        self.labels: list[dict[str, Any]] = []
        self.last_shipment = 10_000
        self.last_number = {carrier.id: self.random.randint(100, 4000) for carrier in CARRIERS}

    def price(self) -> Decimal:
        return Decimal(self.random.randint(8_000, 180_000)) / 100

    def shipment(self, carrier: Carrier) -> Shipment:
        self.last_shipment += self.random.randint(1, 9)
        shipment = Shipment(f"NF-{self.last_shipment}", carrier.id, self.price(), carrier.currency)
        self.shipments.append(shipment)
        return shipment

    def unknown_ref(self) -> str:
        """Far above the numbers that shipment() can reach."""
        return f"NF-{self.random.randint(90_000, 99_999)}"

    def line(self, carrier: Carrier, shipment: Shipment | None = None) -> Line:
        shipment = shipment or self.shipment(carrier)
        description = self.random.choice(carrier.descriptions)
        return Line(shipment.ref, description, shipment.agreed_price)

    def number(self, carrier: Carrier) -> str:
        self.last_number[carrier.id] += self.random.randint(1, 5)
        return carrier.number_style.format(self.last_number[carrier.id])

    def day(self, carrier: Carrier) -> date:
        """A past day, above 12 if the carrier's dates could be read two ways."""
        while True:
            day = FIRST_INVOICE_DAY + timedelta(days=self.random.randint(0, 74))
            if carrier.date_order or day.day > 12:
                return day

    def invoice(self, carrier: Carrier, line_count: int) -> Invoice:
        """A correct invoice for new shipments at their agreed prices."""
        lines = [self.line(carrier) for _ in range(line_count)]
        return make_invoice(carrier, self.number(carrier), self.day(carrier), lines)

    def add_file(self, carrier_id: str, data: bytes, documents: list[Document]) -> None:
        name = f"{len(self.labels) + 1:02d}-{carrier_id}.csv"
        self.files[name] = data
        self.labels.append(
            {
                "file": name,
                "carrier_id": carrier_id,
                "documents": [document_label(document) for document in documents],
            }
        )

    def add_invoices(self, carrier: Carrier, *documents: Document) -> None:
        rows = [row for document in documents for row in document.rows]
        self.add_file(carrier.id, csv_bytes(carrier, rows), list(documents))


# Building correct invoices


def make_invoice(carrier: Carrier, number: str, issued_on: date, lines: list[Line]) -> Invoice:
    subtotal = sum((line.amount for line in lines), Decimal("0.00"))
    tax = (subtotal * carrier.tax_rate).quantize(CENT, ROUND_HALF_UP)
    return Invoice(
        number,
        issued_on,
        carrier.currency,
        subtotal,
        tax,
        subtotal + tax,
        carrier.bank_account,
        lines,
    )


def change_first_line(carrier: Carrier, invoice: Invoice, extra: Decimal) -> Invoice:
    """The same invoice with another first amount. Its sums still add up."""
    first = replace(invoice.lines[0], amount=invoice.lines[0].amount + extra)
    lines = [first, *invoice.lines[1:]]
    return make_invoice(carrier, invoice.number, invoice.issued_on, lines)


# Writing them the way the carrier does


def money_text(carrier: Carrier, amount: Decimal) -> str:
    whole, cents = f"{abs(amount):,.2f}".split(".")
    text = whole.replace(",", carrier.thousands_mark) + carrier.decimal_mark + cents
    return f"-{text}" if amount < 0 else text


def write_rows(carrier: Carrier, invoice: Invoice) -> list[Row]:
    """One row for each line, with the invoice's own values repeated on every row."""
    shared = {
        "number": invoice.number,
        "issued_on": invoice.issued_on.strftime(carrier.date_style),
        "currency": invoice.currency,
        "subtotal": money_text(carrier, invoice.subtotal),
        "tax": money_text(carrier, invoice.tax),
        "total": money_text(carrier, invoice.total),
        "bank_account": invoice.bank_account or "",
    }
    return [
        shared
        | {
            "shipment_ref": line.shipment_ref,
            "description": line.description,
            "amount": money_text(carrier, line.amount),
        }
        for line in invoice.lines
    ]


def csv_bytes(carrier: Carrier, rows: list[Row], columns: dict[str, str] | None = None) -> bytes:
    columns = columns or carrier.columns
    text = io.StringIO()
    writer = csv.writer(text, delimiter=carrier.delimiter, lineterminator="\n")
    writer.writerow(columns.values())
    writer.writerows([row[name] for name in columns] for row in rows)
    return text.getvalue().encode(carrier.encoding)


# Documents and what should happen to them


def clean(carrier: Carrier, invoice: Invoice) -> Document:
    return Document(write_rows(carrier, invoice), "loaded", [], invoice)


def stopped(rows: list[Row], *codes: str) -> Document:
    return Document(rows, "needs_person", sorted(codes))


def on_every_row(rows: list[Row], **values: str) -> list[Row]:
    return [row | values for row in rows]


def overcharged_without_tax(batch: Batch, carrier: Carrier, invoice: Invoice) -> Document:
    """The first price was raised, the subtotal was not, and the tax was left out."""
    rows = write_rows(carrier, invoice)
    raised = invoice.lines[0].amount + batch.random.randint(10, 60)
    rows[0]["amount"] = money_text(carrier, raised)
    rows = on_every_row(rows, tax="")
    return stopped(rows, "missing_field", "price_differs", "lines_do_not_add_up")


def credit_without_shipment(batch: Batch, carrier: Carrier) -> Document:
    line = Line("", "Goodwill credit for a late delivery", -batch.price())
    invoice = make_invoice(carrier, batch.number(carrier), batch.day(carrier), [line])
    return stopped(write_rows(carrier, invoice), "credit_note", "missing_field")


def typing_mistakes(batch: Batch, carrier: Carrier) -> Document:
    """An amount with letters in it, a shipment nobody booked, and a wrong total."""
    unknown = Line(batch.unknown_ref(), carrier.descriptions[0], batch.price())
    lines = [batch.line(carrier), unknown]
    invoice = make_invoice(carrier, batch.number(carrier), batch.day(carrier), lines)
    rows = write_rows(carrier, replace(invoice, total=invoice.total + 9))
    rows[0]["amount"] = f"{lines[0].amount:.0f}.OO"
    return stopped(rows, "bad_value", "shipment_unknown", "total_does_not_add_up")


def two_totals(batch: Batch, carrier: Carrier) -> Document:
    """The rows disagree on the total, and the subtotal does not match the lines."""
    invoice = batch.invoice(carrier, 2)
    rows = write_rows(carrier, replace(invoice, subtotal=invoice.subtotal - 10))
    rows[1]["total"] = money_text(carrier, invoice.total + 25)
    return stopped(rows, "bad_value", "lines_do_not_add_up")


def someone_elses_shipment(batch: Batch, carrier: Carrier, owner: Carrier) -> Document:
    """Another carrier's shipment, new bank details, and a day and month that could swap."""
    line = replace(batch.line(owner), description=carrier.descriptions[0])
    invoice = make_invoice(carrier, batch.number(carrier), unclear_day(batch), [line])
    invoice = replace(invoice, bank_account="DE00 TEST 9999 9999 9999")
    # The price was agreed in the owner's currency, so it cannot be right either.
    codes = ["ambiguous_date", "shipment_of_other_carrier", "price_differs", "bank_changed"]
    return stopped(write_rows(carrier, invoice), *codes)


def unknown_shipment_wrong_total(batch: Batch, carrier: Carrier) -> Document:
    lines = [Line(batch.unknown_ref(), carrier.descriptions[0], batch.price()), batch.line(carrier)]
    invoice = make_invoice(carrier, batch.number(carrier), unclear_day(batch), lines)
    invoice = replace(invoice, total=invoice.total + CENT)
    codes = ["ambiguous_date", "shipment_unknown", "total_does_not_add_up"]
    return stopped(write_rows(carrier, invoice), *codes)


def credit_for_loaded(batch: Batch, carrier: Carrier, loaded: Invoice) -> Document:
    """Pays back a loaded invoice. Minus the price is not the agreed price either."""
    lines = [replace(line, amount=-line.amount) for line in loaded.lines]
    invoice = make_invoice(carrier, batch.number(carrier), batch.day(carrier), lines)
    codes = ["credit_note", "price_differs", "shipment_already_billed"]
    return stopped(write_rows(carrier, invoice), *codes)


def same_number_higher_price(carrier: Carrier, loaded: Invoice) -> Document:
    """A loaded invoice sent again for more money, with next year typed by mistake."""
    invoice = change_first_line(carrier, loaded, Decimal("40.00"))
    invoice = replace(invoice, issued_on=loaded.issued_on.replace(year=2027))
    codes = ["same_number_different_content", "price_differs", "date_in_future"]
    return stopped(write_rows(carrier, invoice), *codes)


def same_number_new_bank(batch: Batch, carrier: Carrier, loaded: Invoice) -> Document:
    """A loaded invoice sent again with one more shipment and other bank details."""
    lines = [*loaded.lines, batch.line(carrier)]
    invoice = make_invoice(carrier, loaded.number, loaded.issued_on, lines)
    invoice = replace(invoice, bank_account="GB00 TEST 8888 8888 8888")
    codes = ["same_number_different_content", "bank_changed"]
    return stopped(write_rows(carrier, invoice), *codes)


def billed_ahead(batch: Batch, carrier: Carrier, loaded: Invoice, owner: Carrier) -> Document:
    """Dated in August, for a shipment that was billed before and another carrier's."""
    not_theirs = replace(batch.line(owner), description=carrier.descriptions[0])
    lines = [loaded.lines[0], not_theirs]
    day = date(2026, 8, batch.random.randint(13, 28))
    invoice = make_invoice(carrier, batch.number(carrier), day, lines)
    codes = ["date_in_future", "shipment_already_billed", "shipment_of_other_carrier"]
    return stopped(write_rows(carrier, invoice), *codes, "price_differs")


def written_differently(carrier: Carrier, loaded: Invoice) -> Document:
    """The same invoice exported by another program: only the look has changed."""
    rows = write_rows(carrier, loaded)
    rows.reverse()
    for row in rows:
        row["number"] = row["number"].replace("/", "-")
        row["bank_account"] = row["bank_account"].replace(" ", "").lower()
        for name in ["amount", "subtotal", "tax", "total"]:
            row[name] = row[name].replace(carrier.thousands_mark, "") + " €"
    return Document(rows, "duplicate")


def unclear_day(batch: Batch) -> date:
    """Day and month are different and both could be a month."""
    month, day = batch.random.sample(range(1, 7), 2)
    return date(2026, month, day)


# The whole set


def build(seed: int) -> Batch:
    """The order matters: a duplicate has to come after the invoice it repeats."""
    batch = Batch(seed)

    def good(carrier: Carrier, line_count: int = 1) -> Document:
        return clean(carrier, batch.invoice(carrier, line_count))

    def broken_file(carrier: Carrier, data: bytes, code: str) -> None:
        batch.add_file(carrier.id, data, [Document([], "rejected", [code])])

    first_harbour = batch.invoice(HARBOUR, 2)
    batch.add_invoices(HARBOUR, clean(HARBOUR, first_harbour))

    first_nordwind = batch.invoice(NORDWIND, 3)
    batch.add_invoices(NORDWIND, clean(NORDWIND, first_nordwind), good(NORDWIND), good(NORDWIND, 2))

    first_prairie = batch.invoice(PRAIRIE, 2)
    batch.add_invoices(PRAIRIE, clean(PRAIRIE, first_prairie))

    # The faulty one stops, so the corrected one below is not a repeat of anything.
    corrected_later = batch.invoice(HARBOUR, 2)
    second_harbour = batch.invoice(HARBOUR, 1)
    batch.add_invoices(
        HARBOUR,
        clean(HARBOUR, second_harbour),
        overcharged_without_tax(batch, HARBOUR, corrected_later),
        good(HARBOUR, 3),
    )

    batch.add_invoices(
        PRAIRIE, good(PRAIRIE), good(PRAIRIE, 2), credit_without_shipment(batch, PRAIRIE)
    )
    batch.add_invoices(NORDWIND, someone_elses_shipment(batch, NORDWIND, HARBOUR))
    broken_file(
        HARBOUR, b"\x89PNG\r\n\x1a\n\x00\x00" + batch.random.randbytes(300), "unreadable_file"
    )
    batch.add_invoices(PRAIRIE, good(PRAIRIE), two_totals(batch, PRAIRIE), good(PRAIRIE, 3))

    same_file_again = csv_bytes(HARBOUR, write_rows(HARBOUR, first_harbour))
    batch.add_file(HARBOUR.id, same_file_again, [Document([], "duplicate")])

    # Exactly 0.50 above the agreed price is still allowed.
    at_the_limit = change_first_line(HARBOUR, batch.invoice(HARBOUR, 2), Decimal("0.50"))
    batch.add_invoices(
        HARBOUR, typing_mistakes(batch, HARBOUR), clean(HARBOUR, at_the_limit), good(HARBOUR)
    )

    no_bank = replace(batch.invoice(NORDWIND, 2), bank_account=None)
    batch.add_invoices(
        NORDWIND,
        clean(NORDWIND, no_bank),
        unknown_shipment_wrong_total(batch, NORDWIND),
        good(NORDWIND),
    )
    broken_file(PRAIRIE, b"", "empty_file")
    batch.add_invoices(HARBOUR, credit_for_loaded(batch, HARBOUR, first_harbour))
    batch.add_invoices(PRAIRIE, same_number_higher_price(PRAIRIE, first_prairie), good(PRAIRIE))
    batch.add_invoices(HARBOUR, clean(HARBOUR, corrected_later), good(HARBOUR))

    # The carrier changed its export: one file lost a column, one renamed a column.
    without_total = {ours: name for ours, name in PRAIRIE.columns.items() if ours != "total"}
    add_unknown_layout(batch, PRAIRIE, without_total)
    add_unknown_carrier(batch, "swift-parcels", HARBOUR, 1)

    batch.add_invoices(
        NORDWIND, billed_ahead(batch, NORDWIND, first_nordwind, PRAIRIE), good(NORDWIND, 2)
    )
    batch.add_invoices(NORDWIND, written_differently(NORDWIND, first_nordwind))
    broken_file(NORDWIND, b"PK\x03\x04\x14\x00" + batch.random.randbytes(300), "unreadable_file")
    batch.add_invoices(HARBOUR, same_number_new_bank(batch, HARBOUR, second_harbour))
    add_unknown_layout(batch, HARBOUR, HARBOUR.columns | {"number": "Document Reference"})
    broken_file(NORDWIND, csv_bytes(NORDWIND, []), "empty_file")
    add_unknown_carrier(batch, "delta-road", PRAIRIE, 2)

    batch.add_invoices(PRAIRIE, good(PRAIRIE, 2))
    a_little_less = change_first_line(PRAIRIE, batch.invoice(PRAIRIE, 2), Decimal("-0.35"))
    batch.add_invoices(PRAIRIE, clean(PRAIRIE, a_little_less))
    batch.add_invoices(HARBOUR, good(HARBOUR), good(HARBOUR, 2))

    # The carrier can be a day ahead of the server, so tomorrow's date is fine.
    tomorrow = replace(batch.invoice(NORDWIND, 1), issued_on=TODAY + timedelta(days=1))
    batch.add_invoices(NORDWIND, clean(NORDWIND, tomorrow), good(NORDWIND, 3))
    return batch


def add_unknown_layout(batch: Batch, carrier: Carrier, columns: dict[str, str]) -> None:
    """Two invoices, but nobody can tell without a column map, so one document."""
    invoices = [batch.invoice(carrier, 1), batch.invoice(carrier, 2)]
    rows = [row for invoice in invoices for row in write_rows(carrier, invoice)]
    batch.add_file(carrier.id, csv_bytes(carrier, rows, columns), [stopped([], "no_column_map")])


def add_unknown_carrier(batch: Batch, carrier_id: str, layout: Carrier, count: int) -> None:
    """A carrier Northgate has never used. Its file counts as one document."""
    rows = []
    for _ in range(count):
        line = Line(batch.unknown_ref(), layout.descriptions[0], batch.price())
        invoice = make_invoice(layout, batch.number(layout), batch.day(layout), [line])
        rows += write_rows(layout, replace(invoice, bank_account="TEST 7777 7777"))
    batch.add_file(carrier_id, csv_bytes(layout, rows), [stopped([], "carrier_unknown")])


# Writing the files


def document_label(document: Document) -> dict[str, Any]:
    invoice = asdict(document.invoice) if document.invoice else None
    return {"outcome": document.outcome, "codes": document.codes, "invoice": invoice}


def reference(batch: Batch) -> dict[str, Any]:
    settings = ["columns", "date_order", "decimal_mark", "delimiter", "encoding"]
    return {
        "carriers": [
            {
                "id": carrier.id,
                "name": carrier.name,
                "bank_account": carrier.bank_account,
                "column_map": {name: getattr(carrier, name) for name in settings},
            }
            for carrier in CARRIERS
        ],
        "shipments": [asdict(shipment) for shipment in batch.shipments],
    }


def json_bytes(content: dict[str, Any]) -> bytes:
    def as_text(value: object) -> str:
        return f"{value:.2f}" if isinstance(value, Decimal) else str(value)

    text = json.dumps(content, indent=2, ensure_ascii=False, default=as_text)
    return (text + "\n").encode()


def generate(seed: int, out: Path) -> Batch:
    batch = build(seed)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in batch.files.items():
        (out / name).write_bytes(data)
    (out / "reference.json").write_bytes(json_bytes(reference(batch)))
    labels = {"today": TODAY.isoformat(), "files": batch.labels}
    (out / "labels.json").write_bytes(json_bytes(labels))
    return batch


def main() -> None:
    parser = argparse.ArgumentParser(description="Write invented invoices with known answers.")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", type=Path, default=Path("evaluation/data"))
    options = parser.parse_args()
    batch = generate(options.seed, options.out)
    count = sum(len(file["documents"]) for file in batch.labels)
    print(f"Wrote {count} documents in {len(batch.files)} files to {options.out}")


if __name__ == "__main__":
    main()
