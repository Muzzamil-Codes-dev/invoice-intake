"""A carrier's CSV to invoices, using that carrier's saved column map."""

import csv
import io
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from invoice_intake.model import (
    COLUMNS_SHIFTED,
    Invoice,
    Line,
    Reading,
    Reason,
    SourceRow,
    amount_field,
    description_field,
    nothing_read,
    reason,
    shipment_field,
)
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

UTF8_MARK = b"\xef\xbb\xbf"
LABELS = {
    "number": "invoice number",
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
    if _is_in_another_encoding(data, map.encoding):
        message = "The text is saved in another way than usual, so its letters would be garbled."
        return [nothing_read(carrier_id, reason("no_column_map", message))]
    rows = split_rows(decode(data, map.encoding), map.delimiter)
    if len(rows) < 2:
        raise Unreadable("empty_file", "The file has no invoice rows in it.")
    header = [name.strip().casefold() for name in rows[0].cells]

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


def read_header(data: bytes, map: ColumnMap) -> list[str]:
    """The column names as the carrier wrote them."""
    rows = split_rows(decode(data, map.encoding), map.delimiter)
    return [name.strip() for name in rows[0].cells] if rows else []


def _is_in_another_encoding(data: bytes, encoding: str) -> bool:
    """Text with letters such as "ü" that was saved as Windows text instead of UTF-8, or the
    other way round. Windows encodings accept UTF-8 without complaint and give "Ã¼"."""
    if data.isascii() or data.startswith(UTF8_MARK) or encoding.lower().startswith("utf-16"):
        return False
    if encoding.lower().startswith("utf"):
        return not _decodes(data, "utf-8") and _decodes(data, "cp1252") and b"\0" not in data
    return _decodes(data, "utf-8")


def _decodes(data: bytes, encoding: str) -> bool:
    try:
        data.decode(encoding)
    except UnicodeDecodeError:
        return False
    return True


def decode(data: bytes, encoding: str) -> str:
    if data.startswith(UTF8_MARK):
        encoding = "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:  # pictures, PDFs and spreadsheets renamed to .csv
        raise Unreadable("unreadable_file", "The file is damaged or is not a CSV.")
    return text


def split_rows(text: str, delimiter: str) -> list[SourceRow]:
    """Every row with something in it, still numbered as in the file."""
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
    except csv.Error as error:
        message = "The file is damaged: its quotes or columns do not match up."
        raise Unreadable("unreadable_file", message) from error
    if any("\n" in cell or "\r" in cell for row in rows for cell in row):
        # Two stray quotes can turn all the invoices between them into one long cell.
        message = "A cell runs over several lines, which usually means a stray quote mark."
        raise Unreadable("unreadable_file", message)
    return [
        SourceRow(number, tuple(row))
        for number, row in enumerate(rows, start=1)
        if any(cell.strip() for cell in row)
    ]


def _groups(rows: list[SourceRow], positions: dict[str, int]) -> list[list[SourceRow]]:
    """Rows with the same invoice number, in file order. A row without one stands alone."""
    groups: list[list[SourceRow]] = []
    by_number: dict[str, list[SourceRow]] = {}
    for row in rows:
        key = number_key(_cell(row.cells, positions.get("number")))
        if key in by_number:
            by_number[key].append(row)
            continue
        group = [row]
        groups.append(group)
        if key:
            by_number[key] = group
    return groups


def _cell(row: tuple[str, ...], position: int | None) -> str:
    return row[position].strip() if position is not None and position < len(row) else ""


def _what_shifted(
    row: tuple[str, ...], header: list[str], positions: dict[str, int], map: ColumnMap
) -> str | None:
    """How a row shows that a comma is missing or one too many, or None if it is fine."""
    if len(row) < len(header):
        return "has fewer values than the file has columns."
    if any(cell.strip() for cell in row[len(header) :]):
        return "has more values than the file has columns."
    # A comma too many at the end does no harm. One further in front can look the same when the
    # last column is blank, but then a value has landed in the wrong place.
    extra = len(row) - len(header)
    if extra and (_bank_moved(row, positions, extra) or not _is_readable(row, positions, map)):
        return "has a value that cannot be read or is in the wrong column."
    return None


def _bank_moved(row: tuple[str, ...], positions: dict[str, int], extra: int) -> bool:
    """A blank account with something just after it, as far as the extra commas can push it.
    Nothing else would say so, because an invoice may come without bank details."""
    bank = positions.get("bank_account")
    if bank is None or _cell(row, bank):
        return False
    return any(cell.strip() for cell in row[bank + 1 : bank + 1 + extra])


def _is_readable(row: tuple[str, ...], positions: dict[str, int], map: ColumnMap) -> bool:
    parsers: dict[str, Callable[[str], object]] = {
        "number": parse_number,
        "issued_on": lambda text: parse_date(text, map.date_order),
        "currency": parse_currency,
        "shipment_ref": str,
        "amount": lambda text: parse_money(text, map.decimal_mark),
        "subtotal": lambda text: parse_money(text, map.decimal_mark),
        "tax": lambda text: parse_money(text, map.decimal_mark),
        "total": lambda text: parse_money(text, map.decimal_mark),
    }
    for field in parsers.keys() & positions.keys():
        text = _cell(row, positions[field])
        if not text and field in ("number", "shipment_ref", "amount"):
            return False  # every row has these, but may leave the others to another row
        try:
            if text:
                parsers[field](text)
        except BadValue as error:
            if error.code != "ambiguous_date":  # that is a date, in the right place
                return False
    return True


def _reading(
    group: list[SourceRow],
    header: list[str],
    positions: dict[str, int],
    carrier_id: str,
    map: ColumnMap,
) -> Reading:
    problems: list[Reason] = []
    rows: list[Row] = []
    for line_number, source_row in enumerate(group, start=1):
        row = source_row.cells
        shift = _what_shifted(row, header, positions, map)
        if shift:
            # A missing or extra comma moved the values into the wrong columns. Trust none, not
            # even the number: an account could be where it belongs.
            problems.append(reason("bad_value", f"Line {line_number} {shift}", COLUMNS_SHIFTED))
            rows.append({})
        else:
            rows.append({field: _cell(row, position) for field, position in positions.items()})

    def unreadable(field: str, label: str, error: BadValue) -> None:
        problems.append(reason(error.code, f"The {label} {error.message}", field))

    shifted = any(problem.field == COLUMNS_SHIFTED for problem in problems)
    number = None
    if shifted:
        pass  # asked for once a person fills in the rest
    elif number_key(rows[0].get("number", "")):
        try:
            number = parse_number(rows[0]["number"])
        except BadValue as error:
            unreadable("number", LABELS["number"], error)
    else:
        problems.append(reason("missing_field", "There is no invoice number.", "number"))

    def shared[T](field: str, parse: Callable[[str], T]) -> T | None:
        """A value that belongs to the whole invoice. Rows may leave it out but not disagree."""
        values: list[T] = []
        for text in [row[field] for row in rows if row.get(field)]:
            try:
                value = parse(text)
            except BadValue as error:
                unreadable(field, LABELS[field], error)
                return None
            if value not in values:
                values.append(value)
        if len(values) > 1:
            message = f"The {LABELS[field]} is not the same on every row of this invoice."
            problems.append(reason("bad_value", message, field))
            return None
        return values[0] if values else None

    currency = shared("currency", parse_currency)

    def money(text: str) -> Decimal:
        if currency and symbol_disagrees(text, currency):
            raise BadValue("bad_value", f"does not match the currency {currency}.")
        return parse_money(text, map.decimal_mark)

    lines = []
    for line_number, line_row in enumerate(rows, start=1):
        amount = None
        if line_row.get("amount"):
            try:
                amount = money(line_row["amount"])
            except BadValue as error:
                unreadable(amount_field(line_number), f"amount on line {line_number}", error)
        lines.append(
            Line(line_row.get("shipment_ref") or None, line_row.get("description", ""), amount)
        )

    invoice = Invoice(
        carrier_id=carrier_id,
        number=number,
        issued_on=shared("issued_on", lambda text: parse_date(text, map.date_order)),
        currency=currency,
        lines=tuple(lines),
        subtotal=shared("subtotal", money),
        tax=shared("tax", money),
        total=shared("total", money),
        bank_account=shared("bank_account", str),
    )
    return Reading(
        invoice=invoice,
        problems=tuple(problems),
        rows=tuple(group),
        sources=_sources(group, rows, positions),
        sent_banks=tuple(
            dict.fromkeys(row["bank_account"] for row in rows if row.get("bank_account"))
        ),
        bank_unread="bank_account" in positions and shifted,
    )


def _sources(
    group: list[SourceRow], rows: list[Row], positions: dict[str, int]
) -> dict[str, tuple[int, int]]:
    """Where to look for each field. Columns are counted from 1."""
    sources: dict[str, tuple[int, int]] = {}
    for field in LABELS:
        places = [
            (bool(row[field]), source_row.number)
            for source_row, row in zip(group, rows, strict=True)
            if field in row and field in positions
        ]
        if places:
            # The first row that has a value, or the first blank one if none does.
            row_number = next((number for filled, number in places if filled), places[0][1])
            sources[field] = (row_number, positions[field] + 1)

    for line_number, (source_row, row) in enumerate(zip(group, rows, strict=True), start=1):
        names = {
            "shipment_ref": shipment_field(line_number),
            "description": description_field(line_number),
            "amount": amount_field(line_number),
        }
        for field, name in names.items():
            if field in row:
                sources[name] = (source_row.number, positions[field] + 1)
    return sources


def parse_currency(text: str) -> str:
    code = text.upper()
    if len(code) != 3 or not code.isascii() or not code.isalpha():
        raise BadValue("bad_value", "is not a currency code such as EUR.")
    return code
