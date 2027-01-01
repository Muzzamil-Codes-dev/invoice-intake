"""Finds bank details in a document without a model.

New bank details are the likeliest sign of fraud. If a model overlooks them, nothing else
would say so, because an invoice may come without any. So code always looks as well.
It would rather stop an invoice for nothing than miss one.
"""

import re
from collections.abc import Iterable, Sequence

from invoice_intake.model import Reason, reason
from invoice_intake.values import DASHES

SHORTEST_ACCOUNT = 15  # letters and digits of the shortest international account number
SHORTEST_NUMBER = 6  # digits of a sort code, the shortest number that says where money goes
LINES_AROUND = 2  # how far a number can be from the words that say it is an account

# What people put between the groups of a number.
_BETWEEN = rf"[ \t./_·:|{DASHES}]{{0,40}}"
_BETWEEN_LINES = rf"[\s./_·:|{DASHES}]{{0,40}}"

# Letters of other alphabets that look like ours, such as a Cyrillic В in "GВ00".
_LOOK_ALIKES = str.maketrans(
    "АВЕЅІЈКМНОРСТУХаеіјорсухΑΒΕΖΗΙΚΜΝΟΡΤΥΧ", "ABESIJKMHOPCTYXaeijopcyxABEZHIKMNOPTYX"
)


def _account(between: str) -> re.Pattern[str]:
    """Two letters, two digits, a group for the bank, then groups that each have a digit."""
    return re.compile(
        rf"(?:(?<=IBAN)|(?<![A-Z0-9]))[A-Z]{{2}}[0-9]{{2}}{between}[A-Z0-9]{{4}}"
        rf"(?:{between}(?=[A-Z]{{0,3}}[0-9])[A-Z0-9]{{4}}){{1,6}}"
        rf"(?:{between}[0-9][A-Z0-9]{{0,2}})?(?![A-Z0-9])",
        re.IGNORECASE,
    )


_ON_ONE_LINE = _account(_BETWEEN)
_OVER_LINES = _account(_BETWEEN_LINES)
_ABOUT_MONEY = re.compile(
    r"\b(iban|bic|swift|sort code|routing|accounts?|acct|a/c|bank\w*|konto\w*|kto|blz|remit\w*"
    r"|pay\w*|zahl\w*|transfer\w*|überweis\w*|beneficiary|wire)\b",
    re.IGNORECASE,
)
_LONG_NUMBER = re.compile(rf"[0-9](?:{_BETWEEN_LINES}[0-9]){{{SHORTEST_NUMBER - 1},}}")
# Only amounts and days that stand alone. 12.34.56.78 is neither.
_AMOUNT = re.compile(
    r"(?<![0-9.,/\-])(?:[0-9]{1,3}(?:[.,][0-9]{3})+|[0-9]{1,5})[.,][0-9]{2}(?![0-9]|[.,/\-][0-9])"
)
_MONTH, _DAY = "(?:0?[1-9]|1[0-2])", "(?:0?[1-9]|[12][0-9]|3[01])"
_DATE = re.compile(
    rf"(?<![0-9.,/\-])(?:20[0-9]{{2}}-{_MONTH}-{_DAY}"
    rf"|(?:{_DAY}[./-]{_MONTH}|{_MONTH}[./-]{_DAY})[./-]20[0-9]{{2}})(?![0-9]|[.,/\-][0-9])"
)


def find_accounts(lines: Sequence[str]) -> list[tuple[str, int]]:
    """Every international account number once, with the number of the line it starts on."""
    text = "\n".join(lines).translate(_LOOK_ALIKES)
    found: dict[int, tuple[str, int]] = {}
    taken: list[tuple[int, int]] = []
    for pattern in (_ON_ONE_LINE, _OVER_LINES):
        for match in pattern.finditer(text):
            start, end = match.span()
            if len(_letters(match.group())) < SHORTEST_ACCOUNT:
                continue
            if any(start < last and first < end for first, last in taken):
                continue
            taken.append((start, end))
            account = re.sub(rf"[\s./_·:|{DASHES}]+", " ", match.group())
            found[start] = (account, text.count("\n", 0, start) + 1)
    once: dict[str, int] = {}
    for _, (account, line) in sorted(found.items()):
        once.setdefault(account, line)
    return list(once.items())


def accounts_in(lines: Sequence[str]) -> tuple[str, ...]:
    return tuple(account for account, _ in find_accounts(lines))


def has_other_account(lines: Sequence[str], explained: Iterable[str | None]) -> bool:
    """Whether there is a long number near words about money that nobody explained.

    `explained` are the accounts we already have, and numbers that are known to be no account.
    """
    text = "\n".join(lines).translate(_LOOK_ALIKES)
    known = {_letters(item) for item in explained if item}
    # The longest first, or a short one would leave half of a long one behind.
    for item in sorted(known - {""}, key=len, reverse=True):
        text = _whole(item).sub(_as_long, text)
    text = _DATE.sub(_as_long, _AMOUNT.sub(_as_long, text))

    left = text.split("\n")
    for position, line in enumerate(lines):
        if not _ABOUT_MONEY.search(line.translate(_LOOK_ALIKES)):
            continue
        near = "\n".join(left[max(0, position - LINES_AROUND) : position + LINES_AROUND + 1])
        for number in _LONG_NUMBER.findall(near):
            # A sort code and an account number are also inside a British international one.
            if not any(_letters(number) in item for item in known):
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


def _letters(text: str) -> str:
    """Only the letters and digits."""
    return re.sub(r"[\W_]", "", text.translate(_LOOK_ALIKES)).upper()


def _whole(item: str) -> re.Pattern[str]:
    """This number however it is spaced, but not as a part of a longer one."""
    return re.compile(
        r"(?:(?<=IBAN)|(?<![A-Z0-9])(?<![0-9][ ./\-]))"
        + _BETWEEN_LINES.join(map(re.escape, item))
        + r"(?![A-Z0-9]|[ ./\-]{1,2}[0-9])",
        re.IGNORECASE,
    )


def _as_long(match: re.Match[str]) -> str:
    """Something that is no number, with the same lines."""
    return "¤" + "\n" * match.group().count("\n") + "¤"
