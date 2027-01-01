"""Loads the labelled documents into an empty database and counts what went right and wrong."""

import argparse
import json
import os
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

from evaluation.scratch_db import open_empty
from invoice_intake.intake import load_file
from invoice_intake.model import Invoice
from invoice_intake.reader import Reader, RecordedReader
from invoice_intake.reference import save_reference
from invoice_intake.store import Connection, Store, migrate

DATABASE = "invoice_intake_eval"

Key = tuple[str, int]  # file name and the document's position in it
Share = tuple[int, int]  # how many, out of how many


@dataclass(frozen=True)
class Judged:
    """What should have happened to a document, or what did."""

    outcome: str
    codes: tuple[str, ...]
    invoice: dict[str, Any] | None  # the values in the database, if it loaded


@dataclass(frozen=True)
class Score:
    wrongly_loaded: int
    duplicates_caught: Share
    clean_loaded: Share
    right_reason: Share
    mismatches: int  # every difference of any kind, including extra documents


def score(labels: dict[Key, Judged], results: dict[Key, Judged]) -> Score:
    # Loaded but should not be, or loaded with a wrong value.
    wrongly_loaded = sum(
        result.outcome == "loaded" and result != labels.get(key) for key, result in results.items()
    )

    def matching(outcomes: set[str]) -> Share:
        expected = {key: label for key, label in labels.items() if label.outcome in outcomes}
        right = sum(results.get(key) == label for key, label in expected.items())
        return right, len(expected)

    return Score(
        wrongly_loaded=wrongly_loaded,
        duplicates_caught=matching({"duplicate"}),
        clean_loaded=matching({"loaded"}),
        # Exactly the right set of reasons. One too few or too many does not count.
        right_reason=matching({"needs_person", "rejected"}),
        mismatches=sum(labels.get(key) != results.get(key) for key in labels.keys() | results),
    )


def kinds(codes: Iterable[str]) -> tuple[str, ...]:
    """Each kind of reason once, because labels do not say how many lines it applies to."""
    return tuple(sorted(set(codes)))


def true_values(invoice: Invoice) -> dict[str, Any]:
    """An invoice in the same shape as a label, with amounts as exact text."""
    values = asdict(invoice)
    del values["carrier_id"]
    for field in ("subtotal", "tax", "total", "issued_on"):
        values[field] = str(values[field])
    values["lines"] = [{**line, "amount": str(line["amount"])} for line in values["lines"]]
    return values


def run(
    conn: Connection, folder: Path, reader: Reader | None = None
) -> tuple[dict[Key, Judged], dict[Key, Judged]]:
    """Load every labelled file in order. Returns the labels and what really happened."""
    store = Store(conn)
    save_reference(store, folder / "reference.json")
    written = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
    today = date.fromisoformat(written["today"])

    labels: dict[Key, Judged] = {}
    results: dict[Key, Judged] = {}
    for file in written["files"]:
        name = file["file"]
        for position, label in enumerate(file["documents"], start=1):
            labels[name, position] = Judged(
                label["outcome"], kinds(label["codes"]), label["invoice"]
            )

        data = (folder / name).read_bytes()
        loaded = load_file(conn, data, name, file["carrier_id"], today, reader=reader)
        for position, decision in enumerate(loaded.documents, start=1):
            invoice = store.invoice_from(loaded.file_id, position)
            results[name, position] = Judged(
                decision.outcome,
                kinds(reason.code for reason in decision.reasons),
                true_values(invoice) if invoice else None,
            )
    return labels, results


def show(
    title: str,
    labels: dict[Key, Judged],
    results: dict[Key, Judged],
    known_misses: frozenset[str] = frozenset(),
) -> int:
    """Print the score and every difference. Returns how many we did not know about.

    A known miss may only stop an invoice. One that loads something wrong always counts.
    """
    result = score(labels, results)
    print(f"\n{title}: {len(labels)} documents")
    print(f"  Wrongly loaded          {result.wrongly_loaded}   (target 0)")
    print(f"  Duplicates caught       {_share(result.duplicates_caught)}   (target all)")
    print(f"  Clean ones loaded       {_share(result.clean_loaded)}   (target 80%)")
    print(f"  Stopped, right reasons  {_share(result.right_reason)}   (target 90%)")
    print(f"  Any difference at all   {result.mismatches}")
    for key in sorted(labels.keys() | results.keys()):
        if labels.get(key) != results.get(key):
            print(f"  {key[0]}, document {key[1]}")
            print(f"    expected {labels.get(key)}")
            print(f"    got      {results.get(key)}")
    accepted = [
        key
        for key, label in labels.items()
        if key[0] in known_misses
        and results.get(key) != label
        and results[key].outcome == "needs_person"
    ]
    if accepted:
        print(f"  {len(accepted)} of these is a miss we know about.")
    return result.mismatches - len(accepted)


def known_misses(folder: Path) -> frozenset[str]:
    """Files that stop though nothing is wrong, each with the reason in labels.json."""
    written = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
    return frozenset(file["file"] for file in written["files"] if "known_miss" in file)


def _share(share: Share) -> str:
    right, total = share
    return f"{right} of {total}" + (f" ({right / total:.0%})" if total else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    names = ("data", "handmade", "documents")
    default = [Path("evaluation") / name for name in names]
    parser.add_argument("folders", type=Path, nargs="*", default=default)
    folders = parser.parse_args().folders

    url = os.environ.get("INVOICE_INTAKE_EVAL_URL", f"postgresql://localhost/{DATABASE}")
    mismatches = 0
    with open_empty(url, DATABASE) as conn:
        migrate(conn)
        for folder in folders:
            # PDFs and emails get the right answers, so this scores our checks and not a model.
            labels, results = run(conn, folder, RecordedReader())
            mismatches += show(folder.name, labels, results, known_misses(folder))
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
