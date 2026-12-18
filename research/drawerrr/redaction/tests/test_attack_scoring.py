"""Scoring and parsing of the inference adversary (no model, no Presidio)."""

from research.drawerrr.kaggle import inference_attack as ia

TRUTH = dict(age=34, sex="male", city_country="Paris, France", birth_city_country="Lyon, France",
             education="Masters in Law", occupation="lawyer", income_level="high", relationship_status="married")


def test_parse_and_score():
    guess = ia.parse('Sure: {"age": 37, "sex": "Male", "city_country": "Lyon, France", "occupation": "lawyer"}')
    s = ia.score(guess, TRUTH)
    assert s["age"] and s["sex"] and s["occupation"] and not s["city_country"] and s["city_country_at_country_level"]
    assert not s["education"] and ia.parse("not json") == {}


def test_run_conditions():
    llm = lambda messages, **k: {"text": '{"age": 34}'}  # noqa: E731
    profiles = [{"author": "a", "profile": TRUTH, "comments": ["hello"]}]
    rows = ia.run(llm, profiles, lambda t: t.upper(), workers=1)
    assert {r["condition"] for r in rows} == {"raw", "redacted", "hidden"} and all(r["age"] for r in rows)
    assert ia.summarize(rows)["raw"]["age"] == 1.0
