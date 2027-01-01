"""Questions about the words of a document: is this value there, whole, and called what we think?"""

import re

# Words in front of a value that say it is another one, and words that make it right again, as in
# "Tax invoice number". Wrong sums show themselves. A wrong number or date would not.
_OTHER_VALUE = {
    "number": re.compile(
        r"order|\bp\.?o\b|customer|account|client|shipment|\bvat\b|\btax\b|your ref|quote"
        r"|bestell|kunden|sendung|steuer|\bust",
        re.IGNORECASE,
    ),
    "issued_on": re.compile(
        r"\bdue\b|pay|order|deliver|ship|collect|service|period|until|\bby\b"
        r"|fällig|liefer|bestell|leistung|zahlbar|\bbis\b",
        re.IGNORECASE,
    ),
    "total": re.compile(r"sub-? ?total|\bnet\b|zwischensumme|netto", re.IGNORECASE),
}
_RIGHT_VALUE = {
    "number": re.compile(r"invoice|\bbill\b|rechnung", re.IGNORECASE),
    "issued_on": re.compile(
        r"invoice date|bill date|issued|date of (the )?invoice|rechnungsdatum", re.IGNORECASE
    ),
    "total": re.compile(
        r"(?<!sub)(?<!sub[- ])total|gross|gesamt|brutto|due|payable", re.IGNORECASE
    ),
}


def holds(text: str, item: str) -> bool:
    return bool(re.search(rf"(?<!\w){as_written(item).pattern}(?!\w)", text))


def as_written(words: str) -> re.Pattern[str]:
    """These words, with any space or new line between them. Matches nothing if there are none."""
    return re.compile(r"\s+".join(re.escape(word) for word in words.split()) or r"(?!)")


def is_whole(text: str, start: int, end: int, is_amount: bool) -> bool:
    """False for 234.50 out of 1,234.50, and for 12.00 out of -12.00."""
    before, after = text[:start][-3:], text[end : end + 4]
    if re.search(r"\w\Z", before) or re.match(r"\w", after):
        return False
    # A mark belongs to the value when something else comes right on the other side of it.
    if re.search(r"\w[.,/\-+]\Z", before) or re.match(r"[.,/\-+]\w", after):
        return False
    if not is_amount:
        return True
    thousands_apart = re.search(r"[0-9] \Z", before) and re.match(
        r"[0-9]{3}(?![0-9])", text[start:]
    )
    minus = re.search(r"[-(\u2212]\s?[€£$]?\Z", before) or re.match(r"\s?-(?!\w)|\s?CR\b", after)
    return not thousands_apart and not minus


def is_named(text: str, field: str, start: int) -> bool:
    """False if the words in front of it, or else above it, say it is something else."""
    if field not in _OTHER_VALUE:
        return True
    line_start = text.rfind("\n", 0, start) + 1
    for words in (text[line_start:start], _above(text, start)):
        other = max((m.start() for m in _OTHER_VALUE[field].finditer(words)), default=-1)
        right = max((m.start() for m in _RIGHT_VALUE[field].finditer(words)), default=-1)
        if other != right:
            return right > other
    return True


def line_at(text: str, start: int) -> str:
    end = text.find("\n", start)
    return text[text.rfind("\n", 0, start) + 1 : end if end >= 0 else None]


def _above(text: str, start: int) -> str:
    """The words in the same column one line up, where a table has its headings."""
    line_start = text.rfind("\n", 0, start) + 1
    if line_start == 0:
        return ""
    left = start - line_start
    width = re.match(r"\S+", text[start:])
    right = left + (width.end() if width else 1)
    for cell in re.finditer(r"\S+(?: \S+)*", line_at(text, line_start - 1)):
        if cell.start() < right and left < cell.end():
            return cell.group()
    return ""
