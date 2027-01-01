"""The paid run, tried with a reader that costs nothing."""

from decimal import Decimal

import pytest

from evaluation import live
from evaluation.documents import FOLDER
from evaluation.live import LimitReached, WithinLimit
from invoice_intake.reader import NoAnswer, OpenAIReader, Reply
from tests.test_quoted import answer

PRICES = (Decimal("1.00"), Decimal("4.00"))


class Counting:
    name = "counting"

    def __init__(self, fails: bool = False) -> None:
        self.asked = 0
        self.fails = fails

    def read(self, text: str) -> Reply:
        self.asked += 1
        if self.fails:
            raise NoAnswer("No.")
        return Reply(answer(), 1_000, 500)


def test_it_adds_up_what_was_used() -> None:
    reader = WithinLimit(Counting(), *PRICES, Decimal(1))
    reader.read("Invoice")
    reader.read("Invoice")
    assert reader.spent == Decimal("0.006")


def test_it_never_asks_what_could_go_over_the_limit() -> None:
    counting = Counting()
    reader = WithinLimit(counting, *PRICES, Decimal("0.001"))
    with pytest.raises(LimitReached):
        reader.read("Invoice")
    assert counting.asked == 0


def test_a_failed_question_counts_as_the_most_it_can_cost() -> None:
    reader = WithinLimit(Counting(fails=True), *PRICES, Decimal(1))
    with pytest.raises(NoAnswer):
        reader.read("Invoice")
    assert reader.spent == reader.most("Invoice") > Decimal("0.03")


def test_without_yes_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def never(*_: object) -> Reply:
        raise AssertionError("This would have cost money.")

    monkeypatch.setattr(OpenAIReader, "read", never)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    arguments = ["--model", "m", "--input-price", "1", "--output-price", "4", "--limit", "1"]
    assert live.main(arguments) == 0
    assert "Nothing was sent" in capsys.readouterr().out


def test_it_asks_about_every_document_with_text() -> None:
    assert len(live.texts(FOLDER)) == 37
