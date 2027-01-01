"""Reads the made-up PDFs and emails with a real model, once, within a limit in dollars.

It costs money, so it first prints the most it could cost, and does nothing without --yes.
Prices change. Look them up and give them yourself.

  uv run python -m evaluation.live --model NAME --input-price 1.00 --output-price 4.00 --limit 1
"""

import argparse
import json
import os
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from evaluation.documents import FOLDER
from evaluation.score import DATABASE, run, show
from evaluation.scratch_db import open_empty
from invoice_intake.answer import Answer
from invoice_intake.csv_reader import Unreadable
from invoice_intake.document_text import kind_of, split
from invoice_intake.reader import (
    INSTRUCTIONS,
    MOST_OUTPUT_TOKENS,
    NoAnswer,
    OpenAIReader,
    Reader,
    Reply,
)
from invoice_intake.store import migrate

MILLION = Decimal(1_000_000)
SHAPE_LETTERS = len(json.dumps(Answer.model_json_schema()))  # sent along with every question
TRIES = 2  # the reader asks once more when the connection fails


class LimitReached(Exception):
    """Ends the run. A document that was never asked about must not count as a failure."""


class WithinLimit:
    """Passes questions on as long as the worst case still fits."""

    def __init__(
        self, reader: Reader, input_price: Decimal, output_price: Decimal, limit: Decimal
    ) -> None:
        self.name = reader.name
        self.spent = Decimal(0)
        self.questions = 0
        self.failures = 0
        self._reader = reader
        self._input_price = input_price
        self._output_price = output_price
        self._limit = limit

    def cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (input_tokens * self._input_price + output_tokens * self._output_price) / MILLION

    def most(self, text: str) -> Decimal:
        """More than it can cost: one token for every byte, and the longest answer, each try."""
        letters = len((INSTRUCTIONS + text).encode()) + SHAPE_LETTERS + 200
        return TRIES * self.cost(letters, MOST_OUTPUT_TOKENS)

    def read(self, text: str) -> Reply:
        most = self.most(text)
        if self.spent + most > self._limit:
            raise LimitReached(f"The next question could go over ${self._limit}.")
        self.questions += 1
        try:
            reply = self._reader.read(text)
        except NoAnswer:
            self.failures += 1
            self.spent += most  # nobody says what a failed question cost
            raise
        self.spent += self.cost(reply.input_tokens, reply.output_tokens)
        return reply


def texts(folder: Path) -> list[str]:
    """Everything a model would be asked about. Files from carriers we do not know are not."""
    reference = json.loads((folder / "reference.json").read_text(encoding="utf-8"))
    known = {carrier["id"] for carrier in reference["carriers"]}
    found = []
    for file in json.loads((folder / "labels.json").read_text(encoding="utf-8"))["files"]:
        if file["carrier_id"] not in known:
            continue
        data = (folder / file["file"]).read_bytes()
        try:
            parts = split(data, kind_of(data, file["file"])).parts
        except Unreadable:
            continue
        found += ["\n".join(part.lines) for part in parts if part.lines]
    return found


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--input-price", type=Decimal, required=True, help="$ for a million tokens")
    parser.add_argument("--output-price", type=Decimal, required=True, help="the same")
    parser.add_argument("--limit", type=Decimal, required=True, help="$ for the whole run")
    parser.add_argument("--yes", action="store_true", help="really spend it")
    options = parser.parse_args(arguments)
    if min(options.input_price, options.output_price, options.limit) <= 0:
        parser.error("The prices and the limit must be above 0.")

    key = os.environ.get("OPENAI_API_KEY", "")
    if options.yes and not key:
        parser.error("Set OPENAI_API_KEY first.")
    real = OpenAIReader(key or "none", options.model, os.environ.get("OPENAI_BASE_URL"))
    reader = WithinLimit(real, options.input_price, options.output_price, options.limit)
    questions = texts(FOLDER)
    most = sum((reader.most(text) for text in questions), Decimal(0))
    print(f"{len(questions)} questions. At the very most ${most:.2f}, and it stops before", end=" ")
    print(f"${options.limit}.")
    if not options.yes:
        print("Nothing was sent. Add --yes to start.")
        return 0

    url = os.environ.get("INVOICE_INTAKE_EVAL_URL", f"postgresql://localhost/{DATABASE}")
    with open_empty(url, DATABASE) as conn:
        migrate(conn)
        try:
            labels, results = run(conn, FOLDER, reader)
        except LimitReached as error:
            print(f"{error} Stopped after {reader.questions} questions, with no score.")
            return 1
        finally:
            print(f"Asked {reader.questions}, no answer to {reader.failures}.", end=" ")
            print(f"Cost ${reader.spent:.4f} at the prices you gave.")
    show(options.model, labels, results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
