"""Experimental span redaction: typed placeholders for structured personal data inside text.

Deterministic regex detectors only (no ML dependency). An application may pass extra detectors,
for example one wrapping Presidio; sqlguardllm never imports them. This does not stop attribute
inference from context (topic, style): for that, hide the column or use ``aggregate_only``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence

# A detector returns (start, end, LABEL) spans over the text it was given.
Span = tuple[int, int, str]
Detector = Callable[[str], Iterable[Span]]

_LABEL = re.compile(r"[A-Z][A-Z0-9_]{0,31}\Z")
_EMAIL = re.compile(r"(?<![\w.%+\-])[\w.%+\-]{1,64}@(?:[\w\-]{1,63}\.){1,10}[^\W\d_]{2,63}")
_CARD = re.compile(r"(?<![0-9])(?:[0-9][ \-]?){12,18}[0-9](?![0-9])")
_SSN = re.compile(
    r"(?<![0-9])(?!000|666|9[0-9]{2})[0-9]{3}([- ])(?!00)[0-9]{2}\1(?!0000)[0-9]{4}(?![0-9])"
)
_PHONE = re.compile(
    r"(?<![\w+])(?:\+[0-9]{1,3}[ .\-]?)?(?:\([0-9]{2,4}\)[ .\-]?|[0-9]{2,4}[ .\-])"
    r"[0-9]{3,4}[ .\-][0-9]{3,4}(?!\w)|(?<![\w+])\+[0-9]{8,15}(?!\w)"
)
_IBAN = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?![A-Za-z0-9])"
)
_OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])"
_IPV4 = re.compile(rf"(?<![0-9.])(?:{_OCTET}\.){{3}}{_OCTET}(?![0-9])(?!\.[0-9])")


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        number = int(char)
        if index % 2:
            number = number * 2 - 9 if number > 4 else number * 2
        total += number
    return total % 10 == 0


def _iban_ok(text: str) -> bool:
    compact = text.replace(" ", "")
    if not 15 <= len(compact) <= 34:
        return False
    moved = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1


def _card(text: str) -> Iterable[Span]:
    for match in _CARD.finditer(text):
        digits = re.sub(r"[ \-]", "", match.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            yield match.start(), match.end(), "CARD"


def _iban(text: str) -> Iterable[Span]:
    for match in _IBAN.finditer(text):
        if _iban_ok(match.group()):
            yield match.start(), match.end(), "IBAN"


def _phone(text: str) -> Iterable[Span]:
    for match in _PHONE.finditer(text):
        if 8 <= len(re.sub(r"[^0-9]", "", match.group())) <= 15:
            yield match.start(), match.end(), "PHONE"


def _plain(pattern: re.Pattern[str], label: str) -> Detector:
    def detect(text: str) -> Iterable[Span]:
        return [(m.start(), m.end(), label) for m in pattern.finditer(text)]

    return detect


# Order is priority when spans overlap: the first label wins for the merged span.
BUILTIN_DETECTORS: tuple[Detector, ...] = (
    _card,
    _iban,
    _plain(_EMAIL, "EMAIL"),
    _plain(_SSN, "NATIONAL_ID"),
    _phone,
    _plain(_IPV4, "IP"),
)


def redact_spans(text: str, extra: Sequence[Detector] = ()) -> str:
    """``text`` with each detected span replaced by ``<LABEL>``; overlaps merge into one span.

    A malformed span or label from an extra detector raises ``ValueError`` instead of
    returning text, so a faulty detector can never let a value through.
    """
    found: list[tuple[int, int, int]] = []  # start, end, index into labels (= priority order)
    labels: list[str] = []
    for detector in (*BUILTIN_DETECTORS, *extra):
        for span in detector(text):
            start, end, label = span
            if (
                type(start) is not int
                or type(end) is not int
                or not 0 <= start < end <= len(text)
                or not isinstance(label, str)
                or not _LABEL.match(label)
            ):
                raise ValueError("invalid span from detector")
            found.append((start, end, len(labels)))
            labels.append(label)
    found.sort(key=lambda item: (item[0], item[2]))
    out: list[str] = []
    cursor = 0
    index = 0
    while index < len(found):
        start, end, first = found[index]
        best = first
        index += 1
        while index < len(found) and found[index][0] < end:
            end = max(end, found[index][1])
            best = min(best, found[index][2])
            index += 1
        out.append(text[cursor:start])
        out.append(f"<{labels[best]}>")
        cursor = end
    out.append(text[cursor:])
    return "".join(out)
