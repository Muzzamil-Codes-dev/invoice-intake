"""The shape of what a model answers about one document, and of what we keep of it."""

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict


class _Shape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Quoted(_Shape):
    value: str  # exactly as it is written in the document
    quote: str  # the value with the words around it, also exactly as written


class AnswerLine(_Shape):
    shipment: Quoted | None
    description: Quoted | None
    amount: Quoted | None


class Answer(_Shape):
    invoice_count: int
    number: Quoted | None
    issued_on: Quoted | None
    currency: Quoted | None
    lines: list[AnswerLine]
    subtotal: Quoted | None
    tax: Quoted | None
    total: Quoted | None
    bank_account: Quoted | None


@dataclass(frozen=True)
class SavedAnswer:
    """What came back for one part of a file, kept with the file."""

    reader: str
    answer: Answer | None
    problem: str | None = None  # why there is no answer
    input_tokens: int = 0
    output_tokens: int = 0
