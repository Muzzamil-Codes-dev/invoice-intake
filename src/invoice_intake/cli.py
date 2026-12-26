"""The command line: setup-demo, load and status."""

import argparse
import os
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from invoice_intake.checks import PRICE_TOLERANCE
from invoice_intake.intake import FileResult, load_file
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
    setup.add_argument(
        "reference", type=Path, nargs="?", default=Path("evaluation/data/reference.json")
    )
    load = commands.add_parser("load", help="load CSV files from one carrier")
    load.add_argument("--carrier", required=True, help="the carrier's id, such as harbour")
    load.add_argument("files", type=Path, nargs="+", metavar="FILE")
    commands.add_parser("status", help="show what happened to everything so far")

    options = parser.parse_args(arguments)
    url = os.environ.get("INVOICE_INTAKE_DATABASE_URL", DEFAULT_URL)
    if options.command == "setup-demo":
        create_database(url)
    with connect(url) as conn:
        if options.command == "setup-demo":
            return _setup(conn, options.reference)
        if options.command == "load":
            return _load(conn, options.carrier, options.files)
        return _status(conn)


def _setup(conn: Connection, reference: Path) -> int:
    migrate(conn)
    with conn.transaction():
        save_reference(Store(conn), reference)
    print("Ready.")
    return 0


def _load(conn: Connection, carrier_id: str, paths: list[Path]) -> int:
    today = datetime.now(UTC).date()
    tolerance = Decimal(os.environ.get("INVOICE_INTAKE_PRICE_TOLERANCE", str(PRICE_TOLERANCE)))
    failed = False
    for path in paths:
        try:
            data = path.read_bytes()
        except OSError as error:
            print(f"{path}: could not be opened ({error.strerror})", file=sys.stderr)
            failed = True
            continue
        _show(path, load_file(conn, data, path.name, carrier_id, today, tolerance))
    return 1 if failed else 0


def _show(path: Path, result: FileResult) -> None:
    print(path.name)
    for number, decision in zip(result.numbers, result.documents, strict=True):
        print(f"  {number or '(no invoice number)'}: {SHOWN_AS[decision.outcome]}")
        if decision.duplicate_of:
            print(f"    - Already loaded as record {decision.duplicate_of}.")
        for found in decision.reasons:
            print(f"    - {found.message}")


def _status(conn: Connection) -> int:
    store = Store(conn)
    print(f"Files: {store.file_count()}")
    for outcome, count in store.outcome_counts():
        print(f"  {SHOWN_AS[outcome]}: {count}")
    print("Reasons, most common first:")
    for code, count in store.reason_counts():
        print(f"  {code}: {count}")
    return 0
