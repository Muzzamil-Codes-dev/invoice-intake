"""Finds bank details in a document without a model.

New bank details are the likeliest sign of fraud. If a model overlooks them, nothing else
would say so, because an invoice may come without any. So code always looks as well.
It would rather stop an invoice for nothing than miss one.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence

from invoice_intake.model import Reason, reason
from invoice_intake.values import DASHES, MONTH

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
# The words for a bank are in one list, and every rule about them uses it.
BANK = (
    r"(?:bank\w*|accounts?|acct|a/c|iban|konto\w*|kto|(?:payment|remittance) details"
    r"|zahlungs(?:daten|verbindung))"
)
_ABOUT_MONEY = re.compile(
    rf"\b(?:{BANK}|bic|swift|sort code|routing|blz|remit\w*|pay\w*|zahl\w*|transfer\w*"
    r"|überweis\w*|settle\w*|beneficiary|wire)\b",
    re.IGNORECASE,
)
_NEW = (
    r"(?<!never )(?<!not )\b"
    r"(?:new|chang\w*|updat\w*|different|moved|switched|neue\w*|ge[aä]ndert\w*)"
)
_NEW_BANK = re.compile(
    rf"(?:{_NEW}\b[^.]{{0,40}}\b{BANK}|\b{BANK}\b[^.]{{0,40}}{_NEW})\b", re.IGNORECASE
)
# Numbers that say themselves that they are something else. Only one each, and no longer than a
# phone number, or an account right behind it would be excused as well.
_OTHER_NUMBER = re.compile(
    r"(?:\b(?:tel|telefon|telephone|phone|mobile?|cell|fax|vat|tax|ust-?id\w*|steuernummer"
    r"|company|registration|registered|hrb|po|purchase order)\b"
    r"(?:[ .:#/()+\-]|\b(?:no|nr|num|number|reg|id|in)\b){0,12}(?:\b(?:gb|de|ie|nl|at|fr) ?)?"
    r"|(?<!\w)\+)[0-9](?:[ ./()\-]{0,2}[0-9]){3,14}(?![ ./()\-]?[0-9])",
    re.IGNORECASE,
)
_EMAIL_ADDRESS = re.compile(r"\S+@\S+")
_INTERNATIONAL = re.compile(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,}")
_LONG_NUMBER = re.compile(rf"[0-9](?:{_BETWEEN_LINES}[0-9]){{{SHORTEST_NUMBER - 1},}}")
# Only amounts and days that stand alone. 12.34.56.78 is neither.
_AMOUNT = re.compile(
    r"(?<![0-9.,/\-])(?:[0-9]{1,3}(?:[.,][0-9]{3})+|[0-9]{1,5})[.,][0-9]{2}(?![0-9]|[.,/\-][0-9])"
)
_MONTH_NUMBER, _DAY = "(?:0?[1-9]|1[0-2])", "(?:0?[1-9]|[12][0-9]|3[01])"
_DATE = re.compile(
    rf"(?<![0-9.,/\-])(?:20[0-9]{{2}}-{_MONTH_NUMBER}-{_DAY}"
    rf"|(?:{_DAY}[./-]{_MONTH_NUMBER}|{_MONTH_NUMBER}[./-]{_DAY})[./-]20[0-9]{{2}})(?![0-9]|[.,/\-][0-9])"
    rf"|(?<![0-9])[0-9]{{1,2}}(?:st|nd|rd|th|\.)? {MONTH},? 20[0-9]{{2}}(?![0-9])",
    re.IGNORECASE,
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


def has_other_account(lines: Sequence[str], explained: Iterable[str | None]) -> bool:
    """Whether there is a long number near words about money that nobody explained.

    `explained` are the accounts we already have, and numbers that are known to be no account.
    """
    lines = [_plain_digits(line) for line in lines]
    text = "\n".join(lines).translate(_LOOK_ALIKES)
    everything = _letters(text)
    known = {
        key for item in explained if item and (key := _letters(_plain_digits(item))) in everything
    }
    # The longest first, or a short one would leave half of a long one behind.
    for item in sorted(known - {""}, key=len, reverse=True):
        text = _whole(item).sub(_hidden, text)
    text = _DATE.sub(_hidden, _AMOUNT.sub(_hidden, text))
    accounts = [item for item in known if _INTERNATIONAL.fullmatch(item)]

    about_money = [
        bool(_ABOUT_MONEY.search(_EMAIL_ADDRESS.sub(" ", line.translate(_LOOK_ALIKES))))
        for line in lines
    ]
    # "Tel" excuses a number, but not on a line that speaks about paying.
    left = [
        line if about else _OTHER_NUMBER.sub(_hidden, line)
        for line, about in zip(text.split("\n"), about_money, strict=True)
    ]
    for position, about in enumerate(about_money):
        if not about:
            continue
        near = "\n".join(left[max(0, position - LINES_AROUND) : position + LINES_AROUND + 1])
        for number in _LONG_NUMBER.findall(near):
            # A sort code and an account number are also inside a British international one.
            if not any(_letters(number) in account for account in accounts):
                return True
    return False


def unplaced_number(
    lines: Sequence[str], explained: Iterable[str | None], where: str
) -> tuple[Reason, ...]:
    """The reason to stop if there is another account. `where` is "email" or "document"."""
    if has_other_account(lines, explained):
        message = f"The {where} has a number near its bank details that we could not place."
    elif _NEW_BANK.search(" ".join(lines)):
        # Also if there is an account, because it can be the old one. decide.py leaves this
        # reason out when the account is new.
        message = f"The {where} speaks of new bank details."
    else:
        return ()
    return (reason("bank_unread", message, "bank_account"),)


def _plain_digits(text: str) -> str:
    """Digits of every alphabet as ours, and the letters O and l between digits as 0 and 1."""
    text = "".join(str(unicodedata.decimal(x)) if x.isdecimal() else x for x in text)
    return re.sub(r"(?<=[0-9])[lI](?=[0-9])", "1", re.sub(r"(?<=[0-9])[oO](?=[0-9])", "0", text))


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


def _hidden(match: re.Match[str]) -> str:
    """Something that is no number, with the same lines."""
    return "¤" + "\n" * match.group().count("\n") + "¤"
