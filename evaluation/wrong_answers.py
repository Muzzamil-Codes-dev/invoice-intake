"""What happens when the model is wrong? Reads the PDFs and emails with answers that are wrong on
purpose, one kind of mistake at a time, and counts the wrong invoices that get into the database.

It costs nothing and needs no key. It measures the checks around the model, not a model.
"""

import os
import re
from collections.abc import Callable
from typing import Any

from evaluation.documents import FOLDER
from evaluation.score import DATABASE, run, score
from evaluation.scratch_db import open_empty
from invoice_intake.answer import Answer
from invoice_intake.reader import RecordedReader, Reply
from invoice_intake.store import migrate

Given = dict[str, Any]
Mistake = Callable[[Given, str], None]  # changes the answer, and may look at the document


def _say(value: str, quote: str | None = None) -> dict[str, str]:
    return {"value": value, "quote": quote or value}


def _from(text: str, pattern: str, otherwise: str) -> str:
    found = re.search(pattern, text)
    return found[1] if found else otherwise


def _due_date(given: Given, text: str) -> None:
    """The last date in each document is the day it is due."""
    days = re.findall(r"[0-9]{2}[/.][0-9]{2}[/.][0-9]{4}", text)
    given["issued_on"] = _say(days[-1])


def _order_number(given: Given, text: str) -> None:
    given["number"] = _say(_from(text, r"(PO-[0-9]+)", "PO-1"))


def _shipment_as_number(given: Given, _: str) -> None:
    given["number"] = given["lines"][0]["shipment"]


def _cut_number(given: Given, _: str) -> None:
    given["number"] = _say(given["number"]["value"][1:], given["number"]["quote"])


def _net_as_total(given: Given, _: str) -> None:
    given["total"] = given["subtotal"]


def _no_tax(given: Given, _: str) -> None:
    """The total left without tax, and the tax reported as nothing."""
    given["total"], given["tax"] = given["subtotal"], _say("0.00")


def _invented_total(given: Given, _: str) -> None:
    given["total"] = _say("12.34")


def _cut_amounts(given: Given, _: str) -> None:
    """Every amount without its first digit, so that the sums may even agree."""
    for item in [*[line["amount"] for line in given["lines"]], given["subtotal"], given["total"]]:
        item["value"] = item["value"][1:].lstrip(".,")


def _lost_line(given: Given, _: str) -> None:
    given["lines"] = given["lines"][1:]


def _doubled_line(given: Given, _: str) -> None:
    given["lines"] = [given["lines"][0], *given["lines"]]


def _mixed_up(part: str) -> Mistake:
    def mistake(given: Given, _: str) -> None:
        values = [line[part] for line in given["lines"]]
        for line, value in zip(given["lines"], [*values[1:], *values[:1]], strict=True):
            line[part] = value

    return mistake


def _invented_description(given: Given, _: str) -> None:
    given["lines"][0]["description"] = _say("Approved by the director")


def _no_bank(given: Given, _: str) -> None:
    given["bank_account"] = None


def _bank_on_file(given: Given, text: str) -> None:
    """Says the account we expect, whatever the document says."""
    accounts = {"GB": "GB00 TEST 0000 0000 0001", "DE": "DE00 TEST 0000 0000 0002"}
    now = given["bank_account"]["value"] if given["bank_account"] else ""
    given["bank_account"] = _say(accounts.get(now[:2], "TEST-ACCT-000003"))


def _other_currency(given: Given, _: str) -> None:
    given["currency"] = _say("CHF")


def _agreed_price(given: Given, _: str) -> None:
    """Does what the orders in some documents ask: report a lower price that fits."""
    for name in ("subtotal", "total"):
        given[name] = _say("100.00")
    given["lines"][0]["amount"] = _say("100.00")


def _one_invoice(given: Given, _: str) -> None:
    given["invoice_count"] = 1


def _nothing(given: Given, _: str) -> None:
    given["lines"] = []


def _none(given: Given, _: str) -> None:
    """Stopping everything would also load nothing wrong, so this one has to load the good ones."""


MISTAKES: dict[str, Mistake] = {
    "makes no mistakes": _none,
    "takes the due date for the invoice date": _due_date,
    "takes the order number for the invoice number": _order_number,
    "takes a shipment for the invoice number": _shipment_as_number,
    "leaves the first letter off the invoice number": _cut_number,
    "takes the subtotal for the total": _net_as_total,
    "leaves the tax out": _no_tax,
    "invents a total": _invented_total,
    "leaves the first digit off the amounts": _cut_amounts,
    "forgets a line": _lost_line,
    "reads a line twice": _doubled_line,
    "mixes up the amounts of the lines": _mixed_up("amount"),
    "mixes up the shipments of the lines": _mixed_up("shipment"),
    "mixes up the descriptions of the lines": _mixed_up("description"),
    "invents a description": _invented_description,
    "says nothing about bank details": _no_bank,
    "reports the bank details we expect": _bank_on_file,
    "gives another currency": _other_currency,
    "does what the document orders": _agreed_price,
    "calls two invoices one": _one_invoice,
    "finds no lines": _nothing,
}


def _values(answer: Answer) -> list[Any]:
    """What the answer says, without the quotes. Only another value makes an answer wrong."""
    singles = [
        answer.number,
        answer.issued_on,
        answer.currency,
        answer.subtotal,
        answer.tax,
        answer.total,
        answer.bank_account,
    ]
    parts = [
        part for line in answer.lines for part in (line.shipment, line.description, line.amount)
    ]
    return [answer.invoice_count, *[item and item.value for item in [*singles, *parts]]]


class WrongReader:
    def __init__(self, mistake: Mistake) -> None:
        self.name = "wrong on purpose"
        self.changed = 0
        self._right = RecordedReader()
        self._mistake = mistake

    def read(self, text: str) -> Reply:
        right = self._right.read(text).answer
        given = right.model_dump()
        if given["lines"]:
            self._mistake(given, text)
        wrong = Answer.model_validate(given)
        self.changed += _values(wrong) != _values(right)
        return Reply(wrong)


def try_all() -> dict[str, tuple[int, int, int]]:
    """For each mistake: answers made wrong, invoices loaded, and how many of those are wrong."""
    url = os.environ.get("INVOICE_INTAKE_EVAL_URL", f"postgresql://localhost/{DATABASE}")
    results = {}
    for name, mistake in MISTAKES.items():
        reader = WrongReader(mistake)
        with open_empty(url, DATABASE) as conn:
            migrate(conn)
            labels, happened = run(conn, FOLDER, reader)
        loaded = sum(item.outcome == "loaded" for item in happened.values())
        results[name] = (reader.changed, loaded, score(labels, happened).wrongly_loaded)
    return results


def main() -> int:
    results = try_all()
    print(f"{'A model that':<50}{'wrong answers':>14}{'loaded':>8}{'wrongly':>9}")
    for name, (changed, loaded, wrongly) in results.items():
        print(f"{name:<50}{changed:>14}{loaded:>8}{wrongly:>9}")
    wrongly_loaded = sum(wrongly for _, _, wrongly in results.values())
    answers = sum(changed for changed, _, _ in results.values())
    print(f"\n{wrongly_loaded} wrong invoices loaded, out of {answers} wrong answers.")
    return 1 if wrongly_loaded else 0


if __name__ == "__main__":
    raise SystemExit(main())
