"""A suggested column map for a new layout. What the file does not prove is left to a person."""

import re
import unicodedata
from dataclasses import dataclass

from invoice_intake.csv_reader import ColumnMap, Unreadable, decode, split_rows
from invoice_intake.model import SourceRow
from invoice_intake.values import BadValue, DateOrder, DecimalMark, parse_date, parse_money

DELIMITERS = (",", ";", "\t", "|")
ENCODINGS = ("utf-8", "cp1252")
SAMPLE_ROWS = 5
OPTIONAL = {"description", "bank_account"}
MONEY_FIELDS = ("amount", "subtotal", "tax", "total")

# What carriers call each field, in English, German and Dutch. No name is under two fields.
# Names that could mean something else, such as "Reference" or "Order", are left out.
NAMES = {
    "number": (
        *("invoice", "invoice no", "invoice nr", "invoice number", "invoice num", "invoice id"),
        *("inv", "inv no", "inv nr", "inv number", "inv num", "inv id"),
        *("bill no", "bill nbr", "bill number", "document no", "document number"),
        *("rechnung", "rechnungsnr", "rechnungsnummer", "rechnung nr", "belegnr", "belegnummer"),
        *("factuur", "factuurnr", "factuurnummer", "factuur nr"),
    ),
    "issued_on": (
        *("date", "invoice date", "inv date", "bill date", "bill dt", "issue date", "issued on"),
        *("datum", "rechnungsdatum", "belegdatum", "factuurdatum"),
    ),
    "currency": (
        *("currency", "currency code", "invoice currency", "cur", "curr", "ccy"),
        *("währung", "waehrung", "valuta", "munt"),
    ),
    "shipment_ref": (
        *("shipment", "shipment no", "shipment number", "shipment id", "shipment ref"),
        *("shipment reference", "job", "job no", "job number", "job ref"),
        *("load", "load no", "load number", "load id", "load ref"),
        *("booking", "booking no", "booking number", "booking ref"),
        *("consignment", "consignment no", "consignment number", "consignment ref"),
        *("sendung", "sendungsnr", "sendungsnummer", "auftrag", "auftragsnr", "auftragsnummer"),
        *("zending", "zendingnr", "zendingnummer", "zendingsnummer", "opdracht", "opdrachtnummer"),
    ),
    "description": (
        *("description", "line description", "details", "service", "lane"),
        *("beschreibung", "leistung", "bezeichnung", "omschrijving", "dienst"),
    ),
    "amount": (
        *("amount", "line amount", "line amt", "line total", "line net", "line value"),
        *("betrag", "einzelbetrag", "zeilenbetrag", "positionsbetrag"),
        *("bedrag", "regelbedrag", "regeltotaal"),
    ),
    "subtotal": (
        *("subtotal", "sub amt", "sub amount", "net", "net amount", "net total", "total net"),
        *("total excl vat", "zwischensumme", "netto", "nettobetrag", "gesamt netto"),
        *("subtotaal", "nettobedrag", "totaal netto", "totaal excl btw"),
    ),
    "tax": (
        *("tax", "tax amt", "tax amount", "vat", "vat amount", "total vat", "total tax"),
        *("mwst", "mwst betrag", "ust", "steuer", "steuerbetrag", "umsatzsteuer"),
        *("mehrwertsteuer", "btw", "btw bedrag"),
    ),
    "total": (
        *("total", "total amount", "total due", "amount due", "invoice total", "invoice amount"),
        *("grand total", "gross", "gross amount", "gross total", "total gross", "total incl vat"),
        *("gesamt", "gesamtbetrag", "gesamtsumme", "rechnungsbetrag", "endbetrag", "brutto"),
        *("bruttobetrag", "gesamt brutto"),
        *("totaal", "totaalbedrag", "factuurbedrag", "eindtotaal", "bruto", "totaal incl btw"),
    ),
    "bank_account": (
        *("iban", "bank", "bank account", "bank details", "account", "pay to"),
        *("remit to", "remit acct", "remit account"),
        *("bankverbindung", "bankkonto", "konto", "kontonummer"),
        *("bankrekening", "rekening", "rekeningnummer"),
    ),
}

# Words that may stand beside a known name without changing its meaning, as in "Total (EUR)".
HARMLESS_WORDS = {"in", "eur", "gbp", "usd", "chf", "cad", "sek", "nok", "dkk", "pln"}

# A column with one of these may hold bank details, even if we do not know its full name.
BANK_WORDS = {"iban", "bank", "bic", "swift", "account", "acct", "konto", "rekening", "remit"}


@dataclass(frozen=True)
class Suggestion:
    header: list[str]
    sample_rows: list[list[str]]
    map: ColumnMap
    unsure: tuple[str, ...]  # what a person has to choose


def suggest(data: bytes, delimiter: str | None = None, encoding: str | None = None) -> Suggestion:
    encoding = encoding or _encoding(data)
    text = decode(data, encoding)
    delimiter = delimiter or _delimiter(text)
    rows = split_rows(text, delimiter)
    if len(rows) < 2:
        raise Unreadable("empty_file", "The file has no invoice rows in it.")
    header = [name.strip() for name in rows[0].cells]

    columns, unsure = _columns(header)
    # Values on a row with too many or too few cells may be in the wrong columns.
    whole_rows = [row for row in rows[1:] if _fits(row, len(header))]

    def values(field: str) -> list[str]:
        if field not in columns:
            return []
        position = header.index(columns[field])
        return [row.cells[position].strip() for row in whole_rows]

    date_order = _date_order(values("issued_on"))
    if date_order is None:
        unsure.append("date_order")
    decimal_mark = _decimal_mark([text for field in MONEY_FIELDS for text in values(field)])
    if decimal_mark is None:
        unsure.append("decimal_mark")

    return Suggestion(
        header=header,
        sample_rows=[_as_long_as(header, row) for row in rows[1 : SAMPLE_ROWS + 1]],
        map=ColumnMap(columns, date_order, decimal_mark or ".", delimiter, encoding),
        unsure=tuple(unsure),
    )


def fits_another_delimiter(data: bytes, map: ColumnMap) -> bool:
    """Whether a file that looks damaged is in order once its columns are split differently."""
    for delimiter in DELIMITERS:
        if delimiter == map.delimiter:
            continue
        try:
            rows = split_rows(decode(data, map.encoding), delimiter)
        except Unreadable:
            continue
        width = len(rows[0].cells) if rows else 0
        if width >= len(map.columns) and all(_fits(row, width) for row in rows):
            return True
    return False


def plain(name: str) -> str:
    """A column name without case, punctuation or accents, so "MwSt." and "mwst" are the same."""
    return "".join(_words(name))


def _words(name: str) -> list[str]:
    letters = unicodedata.normalize("NFKD", name.casefold())
    without_accents = "".join(char for char in letters if not unicodedata.combining(char))
    return re.findall(r"[^\W_]+", without_accents)


FIELD_FOR_NAME = {plain(name): field for field, names in NAMES.items() for name in names}


def _encoding(data: bytes) -> str:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "cp1252"
    return "utf-8"


def _delimiter(text: str) -> str:
    """The one that splits the most rows into as many cells as the header has."""
    scores: dict[str, tuple[float, int]] = {}
    damage: Unreadable | None = None
    for delimiter in DELIMITERS:
        try:
            rows = split_rows(text, delimiter)
        except Unreadable as error:
            damage = damage or error
            continue
        width = len(rows[0].cells) if rows else 0
        if width > 1:
            even_rows = sum(_fits(row, width) for row in rows)
            scores[delimiter] = (even_rows / len(rows), width)
    if scores:
        return max(scores, key=lambda delimiter: scores[delimiter])
    if damage:
        raise damage
    return DELIMITERS[0]


def _fits(row: SourceRow, width: int) -> bool:
    """Blank cells after the last column do no harm. The reader, with a map, looks closer."""
    return len(row.cells) >= width and not any(cell.strip() for cell in row.cells[width:])


def _as_long_as(header: list[str], row: SourceRow) -> list[str]:
    cells = list(row.cells[: len(header)])
    return cells + [""] * (len(header) - len(cells))


def _columns(header: list[str]) -> tuple[dict[str, str], list[str]]:
    """The column for each field, and the fields a person has to choose a column for."""
    exact: dict[str, list[str]] = {field: [] for field in NAMES}
    partial: dict[str, list[str]] = {field: [] for field in NAMES}
    for name in header:
        shorter = "".join(word for word in _words(name) if word not in HARMLESS_WORDS)
        if plain(name) in FIELD_FOR_NAME:
            exact[FIELD_FOR_NAME[plain(name)]].append(name)
        elif shorter in FIELD_FOR_NAME:
            partial[FIELD_FOR_NAME[shorter]].append(name)

    columns: dict[str, str] = {}
    unsure: list[str] = []
    for field in NAMES:
        fitting = exact[field] or partial[field]
        if len(fitting) == 1:
            columns[field] = fitting[0]
        elif fitting or field not in OPTIONAL:
            unsure.append(field)
        elif field == "bank_account" and any(BANK_WORDS & set(_words(name)) for name in header):
            unsure.append(field)  # missing it would switch off the check for changed accounts
    return columns, unsure


def _date_order(texts: list[str]) -> DateOrder:
    """Day or month first needs a date such as 25/04 that can only be read one way."""
    year_first = {text for text in texts if _is_date(text, "ymd")}
    year_last = set(texts) - year_first
    day_first = any(_is_date(text, "dmy") and not _is_date(text, "mdy") for text in year_last)
    month_first = any(_is_date(text, "mdy") and not _is_date(text, "dmy") for text in year_last)
    if day_first != month_first:
        return "dmy" if day_first else "mdy"
    open_dates = any(_is_date(text, "dmy") for text in year_last)
    if year_first and not open_dates:
        return "ymd"
    return None


def _is_date(text: str, order: DateOrder) -> bool:
    try:
        parse_date(text, order)
    except BadValue:
        return False
    return True


def _decimal_mark(texts: list[str]) -> DecimalMark | None:
    """Decided by amounts such as 1.234,50 that can only be read with one of the two marks."""
    point = comma = False
    for text in texts:
        if re.fullmatch(r"[^.,]*[.,][0-9]{3}(?![0-9])[^.,]*", text):
            continue  # 1.234 is over a thousand to one carrier and just over one to another
        with_point, with_comma = _is_money(text, "."), _is_money(text, ",")
        point = point or (with_point and not with_comma)
        comma = comma or (with_comma and not with_point)
    if point == comma:
        return None
    return "." if point else ","


def _is_money(text: str, decimal_mark: DecimalMark) -> bool:
    try:
        parse_money(text, decimal_mark)
    except BadValue:
        return False
    return True
