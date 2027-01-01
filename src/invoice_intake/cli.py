"""The command line: setup-demo, load, status and serve."""

import argparse
import os
import sys
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import psycopg
import uvicorn

from invoice_intake import web
from invoice_intake.api import create_app
from invoice_intake.checks import PRICE_TOLERANCE
from invoice_intake.intake import FileResult, load_file
from invoice_intake.reader import OpenAIReader, Reader, RecordedReader
from invoice_intake.reference import save_reference
from invoice_intake.store import Connection, Store, connect, create_database, migrate

DEFAULT_URL = "postgresql://localhost/invoice_intake"
SHOWN_AS = {
    "loaded": "loaded",
    "needs_person": "needs a person",
    "duplicate": "duplicate",
    "rejected": "rejected",
}


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="invoice-intake")
    commands = parser.add_subparsers(dest="command", required=True)

    setup = commands.add_parser("setup-demo", help="create the database and the made-up carriers")
    folders = (Path("evaluation/data"), Path("evaluation/documents"))
    references = [folder / "reference.json" for folder in folders]
    setup.add_argument("reference", type=Path, nargs="*", default=references)
    load = commands.add_parser("load", help="load files from one carrier")
    load.add_argument("--carrier", required=True, help="the carrier's id, such as harbour")
    load.add_argument("files", type=Path, nargs="+", metavar="FILE")
    commands.add_parser("status", help="show what happened to everything so far")

    serve = commands.add_parser("serve", help="open the web page on this computer")
    serve.add_argument("--port", type=int, default=8010)

    options = parser.parse_args(arguments)
    try:
        return _run(options)
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
        problem = "The Postgres tables are missing or out of date. Run setup-demo first."
    except psycopg.OperationalError:
        problem = "Could not open the Postgres database. Is Postgres running, and is setup done?"
    except psycopg.ProgrammingError:
        problem = "INVOICE_INTAKE_DATABASE_URL is not a Postgres URL we can read."
    except (OSError, ValueError) as error:
        problem = str(error)
    print(problem, file=sys.stderr)
    return 1


def _run(options: argparse.Namespace) -> int:
    url = os.environ.get("INVOICE_INTAKE_DATABASE_URL", DEFAULT_URL)
    if options.command == "setup-demo":
        for path in options.reference:
            if not path.is_file():
                raise ValueError(f"{path} is not here. Run this from the project folder.")
        create_database(url)
    with connect(url) as conn:
        if options.command == "setup-demo":
            return _setup(conn, options.reference)
        if options.command == "load":
            return _load(conn, options.carrier, options.files)
        if options.command == "status":
            return _status(conn)
        # These fail here, not in the browser, if setup is not done or not up to date.
        Store(conn).outcome_counts()
        Store(conn).newest_suggestions([])
    return _serve(url, options.port)


def _setup(conn: Connection, references: list[Path]) -> int:
    migrate(conn)
    with conn.transaction():
        for reference in references:
            save_reference(Store(conn), reference)
    print("Ready.")
    return 0


def _load(conn: Connection, carrier_id: str, paths: list[Path]) -> int:
    today = datetime.now(UTC).date()
    tolerance, reader = _price_tolerance(), _reader()
    failed = False
    for path in paths:
        try:
            data = path.read_bytes()
        except OSError as error:
            print(f"{path}: could not be opened ({error.strerror})", file=sys.stderr)
            failed = True
            continue
        try:
            result = load_file(conn, data, path.name, carrier_id, today, tolerance, reader)
        except psycopg.Error as error:
            if conn.closed:
                raise
            # Only the kind of error: its text can quote the invoice.
            kind = type(error).__name__
            print(f"{path}: Postgres refused it, nothing was saved ({kind})", file=sys.stderr)
            failed = True
            continue
        _show(path, result)
    return 1 if failed else 0


def _price_tolerance() -> Decimal:
    text = os.environ.get("INVOICE_INTAKE_PRICE_TOLERANCE", str(PRICE_TOLERANCE))
    try:
        tolerance = Decimal(text)
    except InvalidOperation:
        tolerance = Decimal("NaN")
    if not tolerance.is_finite() or tolerance < 0:
        raise ValueError("INVOICE_INTAKE_PRICE_TOLERANCE must be an amount such as 0.50.")
    return tolerance


def _reader() -> Reader:
    """Who reads PDFs and emails. Nothing leaves this computer unless a model is asked for."""
    chosen = os.environ.get("INVOICE_INTAKE_READER", "recorded")
    if chosen == "recorded":
        return RecordedReader()
    if chosen != "openai":
        raise ValueError("INVOICE_INTAKE_READER must be recorded or openai.")
    key, model = os.environ.get("OPENAI_API_KEY"), os.environ.get("INVOICE_INTAKE_MODEL")
    if not key or not model:
        raise ValueError("To use OpenAI, set OPENAI_API_KEY and INVOICE_INTAKE_MODEL.")
    return OpenAIReader(key, model, os.environ.get("OPENAI_BASE_URL"))


def _printable(text: str) -> str:
    """Text from a file could hold codes that control the terminal."""
    return "".join(letter if letter.isprintable() else "?" for letter in text)


def _show(path: Path, result: FileResult) -> None:
    print(_printable(path.name))
    for number, decision in zip(result.numbers, result.documents, strict=True):
        print(f"  {_printable(number or '(no invoice number)')}: {SHOWN_AS[decision.outcome]}")
        if decision.duplicate_of:
            print(f"    - Already loaded as record {decision.duplicate_of}.")
        for found in decision.reasons:
            print(f"    - {_printable(found.message)}")


def _serve(url: str, port: int) -> int:
    if not (web.BUILT_PAGE / "index.html").is_file():
        raise ValueError(
            "The page is not built yet. In the frontend folder, run npm ci and then npm run build."
        )
    app = create_app(url, _price_tolerance(), _reader())
    web.add_page(app, web.BUILT_PAGE)
    print(f"Open http://127.0.0.1:{port} (press Ctrl+C to stop)")
    # This computer only, because there is no sign-in. No access log: it would name files.
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    return 0


def _status(conn: Connection) -> int:
    store = Store(conn)
    print(f"Files: {store.file_count()}")
    for outcome, count in store.outcome_counts():
        print(f"  {SHOWN_AS[outcome]}: {count}")
    print("Reasons, most common first:")
    for code, count in store.reason_counts():
        print(f"  {code}: {count}")
    return 0
