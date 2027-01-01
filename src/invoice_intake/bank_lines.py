"""Finds bank details in a document without a model.

New bank details are the likeliest sign of fraud. If a model overlooks them, nothing else
would say so, because an invoice may come without any. So code always looks as well.
It would rather stop an invoice for nothing than miss one.
"""

import re
from collections.abc import Iterable, Sequence

from invoice_intake.model import Reason, reason

SHORTEST_ACCOUNT = 15  # letters and digits of the shortest international account number

# Two letters, two digits, a group for the bank, then groups that each have a digit in them.
_ACCOUNT = re.compile(
    r"(?<![A-Z0-9])[A-Z]{2}[0-9]{2} ?[A-Z0-9]{4}"
    r"(?: ?(?=[A-Z]{0,3}[0-9])[A-Z0-9]{4}){1,6}(?: ?[0-9][A-Z0-9]{0,2})?(?![A-Z0-9])",
    re.IGNORECASE,
)
_ABOUT_A_BANK = re.compile(
    r"\b(iban|bic|swift|sort code|routing|accounts?|acct|a/c|bank\w*|konto\w*|remit\w*|pay to)\b",
    re.IGNORECASE,
)
_LONG_NUMBER = re.compile(r"[0-9](?:[ -]?[0-9]){5,}")
_DAY = re.compile(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b")


def accounts_in(lines: Sequence[str]) -> tuple[str, ...]:
    """Every international account number, as it is written, each of them once."""
    found = [match.group() for line in lines for match in _ACCOUNT.finditer(line)]
    kept = [account for account in found if len(account.replace(" ", "")) >= SHORTEST_ACCOUNT]
    return tuple(dict.fromkeys(kept))


def has_other_account(lines: Sequence[str], explained: Iterable[str | None]) -> bool:
    """Whether a line about a bank, or the one below it, has a long number nobody explained.

    `explained` are the accounts we already have, and numbers that are known to be no account.
    """
    known = sorted({text for text in explained if text}, key=len, reverse=True)
    for position, line in enumerate(lines):
        if not _ABOUT_A_BANK.search(line):
            continue
        for near in lines[position : position + 2]:
            for text in known:
                near = near.replace(text, " ")
            if _LONG_NUMBER.search(_DAY.sub(" ", near)):
                return True
    return False


def unplaced_number(
    lines: Sequence[str], explained: Iterable[str | None], where: str
) -> tuple[Reason, ...]:
    """The reason to stop if there is another account. `where` is "email" or "document"."""
    if not has_other_account(lines, explained):
        return ()
    message = f"The {where} has a number near its bank details that we could not place."
    return (reason("bank_unread", message, "bank_account"),)
