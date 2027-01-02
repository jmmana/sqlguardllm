"""What a model may read of a database error."""

from __future__ import annotations

import re


def without_values(detail: str, sql: str) -> str:
    """The database error without the quoted texts that ``sql`` does not have: they can be data.

    ``CAST(name AS INT)`` fails with the name in the message, maybe of a row that the filter
    leaves out, or of one person in a table that only gives totals.
    """
    # Some drivers give "(1054, 'the message')".
    detail = re.sub(r"""^\((\d+), b?(["'])(.*?)(\2\))?$""", r"\1: \3", detail)
    for quote in "\"'":
        end = rf"{quote}(?!\w)"  # the quote of "doesn't" opens and closes nothing
        position = 0
        while opening := re.compile(rf"(?<!\w){quote}").search(detail, position):
            start = opening.end()
            closing = re.compile(end).search(detail, start)
            if closing is None or detail[start : closing.start()] not in sql:
                # Up to the last quote: the value can have quotes of its own.
                last = detail.rfind(quote, start)
                detail = f"{detail[:start]}***{detail[last:] if last > 0 else ''}"
                break
            position = closing.end()
    return re.sub(r"(\bvalue\s*[=:]\s*)-?[\d.]+", r"\1***", detail)
