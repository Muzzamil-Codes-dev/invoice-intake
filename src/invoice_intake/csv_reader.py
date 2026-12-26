"""A carrier's CSV to invoices, using that carrier's saved column map."""

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from invoice_intake.model import Invoice, Line, Reading, Reason, amount_field, nothing_read, reason
from invoice_intake.values import (
    BadValue,
    DateOrder,
    DecimalMark,
    number_key,
    parse_date,
    parse_money,
    symbol_disagrees,
)

LABELS = {
    "issued_on": "invoice date",
    "currency": "currency",
    "subtotal": "subtotal",
    "tax": "tax",
    "total": "total",
    "bank_account": "bank details",
}

Row = dict[str, str]  # our field name to the text in that cell


@dataclass(frozen=True)
class ColumnMap:
    columns: dict[str, str]  # our field name to the carrier's column name
    date_order: DateOrder
    decimal_mark: DecimalMark
    delimiter: str
    encoding: str


class Unreadable(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def read_csv(data: bytes, carrier_id: str, map: ColumnMap) -> list[Reading]:
    rows = _rows(_text(data, map.encoding), map.delimiter)
    if len(rows) < 2:
        raise Unreadable("empty_file", "The file has no invoice rows in it.")
    header = [name.strip().casefold() for name in rows[0]]

    for column in map.columns.values():
        found = header.count(column.casefold())
        if found != 1:
            how = "is missing" if found == 0 else "appears more than once"
            message = f'The column "{column}" {how}, so this file does not match the saved layout.'
            return [nothing_read(carrier_id, reason("no_column_map", message))]
    positions = {field: header.index(name.casefold()) for field, name in map.columns.items()}

    return [
        _reading(group, header, positions, carrier_id, map)
        for group in _groups(rows[1:], positions)
    ]


def _text(data: bytes, encoding: str) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:  # pictures, PDFs and spreadsheets renamed to .csv
        raise Unreadable("unreadable_file", "The file is damaged or is not a CSV.")
    return text


def _rows(text: str, delimiter: str) -> list[list[str]]:
    """Every row with something in it. Strict, so an open quote cannot swallow later rows."""
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
    except csv.Error as error:
        message = "The file is damaged: its quotes or columns do not match up."
        raise Unreadable("unreadable_file", message) from error
    return [row for row in rows if any(cell.strip() for cell in row)]


def _groups(rows: list[list[str]], positions: dict[str, int]) -> list[list[list[str]]]:
    """Rows with the same invoice number, in file order. A row without one stands alone."""
    groups: list[list[list[str]]] = []
    by_number: dict[str, list[list[str]]] = {}
    for row in rows:
        key = number_key(_cell(row, positions.get("number")))
        if key in by_number:
            by_number[key].append(row)
            continue
        group = [row]
        groups.append(group)
        if key:
            by_number[key] = group
    return groups


def _cell(row: list[str], position: int | None) -> str:
    return row[position].strip() if position is not None and position < len(row) else ""


def _reading(
    group: list[list[str]],
    header: list[str],
    positions: dict[str, int],
    carrier_id: str,
    map: ColumnMap,
) -> Reading:
    problems: list[Reason] = []
    rows: list[Row] = []
    for line_number, row in enumerate(group, start=1):
        if any(cell.strip() for cell in row[len(header) :]):
            # An unquoted comma moved every later value one column along. Trust none of them.
            message = f"Line {line_number} has more values than the file has columns."
            problems.append(reason("bad_value", message, amount_field(line_number)))
            rows.append({"number": _cell(row, positions.get("number"))})
        else:
            rows.append({field: _cell(row, position) for field, position in positions.items()})

    number = rows[0].get("number", "")
    if not number_key(number):
        problems.append(reason("missing_field", "There is no invoice number.", "number"))

    def shared[T](field: str, parse: Callable[[str], T]) -> T | None:
        """A value that belongs to the whole invoice. Rows may leave it out but not disagree."""
        values: list[T] = []
        for text in [row[field] for row in rows if row.get(field)]:
            try:
                value = parse(text)
            except BadValue as error:
                problems.append(reason(error.code, error.message, field))
                return None
            if value not in values:
                values.append(value)
        if len(values) > 1:
            message = f"The {LABELS[field]} is not the same on every row of this invoice."
            problems.append(reason("bad_value", message, field))
            return None
        return values[0] if values else None

    currency = shared("currency", _currency)

    def money(text: str) -> Decimal:
        if currency and symbol_disagrees(text, currency):
            raise BadValue("bad_value", f'"{text}" does not match the currency {currency}.')
        return parse_money(text, map.decimal_mark)

    lines = []
    for line_number, line_row in enumerate(rows, start=1):
        amount = None
        if line_row.get("amount"):
            try:
                amount = money(line_row["amount"])
            except BadValue as error:
                problems.append(reason(error.code, error.message, amount_field(line_number)))
        lines.append(
            Line(line_row.get("shipment_ref") or None, line_row.get("description", ""), amount)
        )

    invoice = Invoice(
        carrier_id=carrier_id,
        number=number if number_key(number) else None,
        issued_on=shared("issued_on", lambda text: parse_date(text, map.date_order)),
        currency=currency,
        lines=tuple(lines),
        subtotal=shared("subtotal", money),
        tax=shared("tax", money),
        total=shared("total", money),
        bank_account=shared("bank_account", str),
    )
    return Reading(invoice, tuple(problems))


def _currency(text: str) -> str:
    code = text.upper()
    if len(code) != 3 or not code.isascii() or not code.isalpha():
        raise BadValue("bad_value", f'"{text}" is not a currency code such as EUR.')
    return code
