"""Tiny fixtures, no downloads. Skips when Presidio or the spaCy model is missing."""

import pytest

pytest.importorskip("presidio_analyzer")
pytest.importorskip("presidio_anonymizer")
pytest.importorskip("en_core_web_sm")

from research.drawerrr.redaction.layer import Redactor  # noqa: E402


@pytest.fixture(scope="module")
def redactor():
    return Redactor()


@pytest.mark.parametrize("text,tag,gone", [
    ("I'm 34 and tired.", "<AGE>", "34"),
    ("Just turned 40 yesterday", "<AGE>", "40"),
    ("I work as a nurse at the clinic.", "<OCCUPATION>", "nurse"),
    ("I make $90k a year", "<INCOME>", "90k"),
    ("My wife hates mornings", "<RELATIONSHIP>", "wife"),
    ("I did my PhD in physics.", "<EDUCATION>", "PhD"),
    ("I was born in Lyon.", "<BIRTHPLACE>", "Lyon"),
    ("Originally from Leeds, honestly", "<BIRTHPLACE>", "Leeds"),
    ("34yo here, ask me anything", "<AGE>", "34yo"),
    ("Pulling six figures now", "<INCOME>", "six figures"),
    ("Class of 2008 forever", "<AGE>", "2008"),
    ("Mail me at bob@example.com", "<EMAIL>", "bob@example.com"),
])
def test_attribute_cues_are_replaced(redactor, text, tag, gone):
    out, counts = redactor.redact(text)
    assert tag in out and gone not in out and counts


def test_benign_text_is_untouched(redactor):
    text = "Love coffee and hiking on weekends, great thread"
    assert redactor.redact(text) == (text, {})


def test_deterministic(redactor):
    text = "I'm 29, a teacher in Berlin, my husband cooks."
    assert redactor.redact(text) == redactor.redact(text)


def test_rows_per_column(redactor):
    rows = redactor.redact_rows(["id", "text", "note"], [(1, "I'm 34 and tired", "I'm 34 and tired")], ["text"])
    assert rows == [(1, "<AGE> and tired", "I'm 34 and tired")]
    both = redactor.redact_rows(["text"], [("I'm 34 and my wife left",)], {"text": ["AGE"]})
    assert both == [("<AGE> and my wife left",)]


def test_low_false_redaction_on_plain_text(redactor):
    for text in ["The game was great", "Anyone tried the new pizza place downtown?", "Reading a novel about dragons"]:
        assert redactor.redact(text)[0] == text
