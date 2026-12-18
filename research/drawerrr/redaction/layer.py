"""Deterministic free-text redaction for allowed query results (Presidio + custom recognizers).

Wraps the rows a guard already allowed; it does not touch sqlguardllm core. Same input and same
versions give the same output. Text columns are redacted before the model sees the rows.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

MODEL = "en_core_web_sm"
MODEL_WHEEL = "https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"

JOBS = (
    "accountant actor actress analyst architect artist attorney baker barista biologist bookkeeper "
    "bartender carpenter cashier chef chemist cook dentist designer developer doctor driver economist "
    "editor electrician engineer farmer firefighter journalist lawyer librarian manager mechanic "
    "musician nurse paramedic pharmacist photographer physician physicist pilot plumber police "
    "professor programmer psychologist psychiatrist researcher scientist sculptor server surgeon "
    "teacher technician therapist translator tutor veterinarian waiter waitress writer realtor "
    "paralegal banker consultant cleaner janitor welder machinist roofer teller recruiter "
    "copywriter marketer entrepreneur freelancer lecturer postdoc intern accountant counselor "
    "social worker software engineer data scientist graphic designer sales rep"
).split()
JOBS_RE = "|".join(sorted({j for j in JOBS}, key=len, reverse=True))
DEGREES = r"(?:bachelor'?s?|master'?s?|phd|ph\.d\.?|doctorate|mba|b\.?sc?\.?|m\.?sc?\.?|associate'?s?|undergrad(?:uate)?|grad(?:uate)? school|high school|college|university|uni|med school|law school|diploma)"

# (entity, regex, score). Order irrelevant: Presidio resolves overlaps by score then length.
CUSTOM: list[tuple[str, str, float]] = [
    ("AGE", r"(?i)\b(?:i'?m|i am|im|turned|turning|aged?|am)\s+(?:about\s+|almost\s+|nearly\s+)?\d{2}\b(?:\s*(?:years?|yrs?)\s*old)?", 0.9),
    ("AGE", r"(?i)\b\d{2}\s*(?:years?|yrs?)[\s-]*old\b", 0.9),
    ("AGE", r"(?i)\b(?:in|into)\s+my\s+(?:early\s+|mid\s+|late\s+)?(?:[1-9]0'?s|teens|twenties|thirties|forties|fifties|sixties|seventies|eighties)\b", 0.9),
    ("AGE", r"(?i)\b(?:\d{2}\s*(?:yo|y/o|yr old)|(?:a|an)\s+\d{2}[\s-]*year[\s-]*old)\b", 0.9),
    ("OCCUPATION", rf"(?i)\b(?:i\s+(?:work|worked|am working)\s+(?:as|at|for|in)\s+(?:an?\s+|the\s+)?[\w&'\-]+(?:\s+[\w&'\-]+){{0,3}})", 0.85),
    ("OCCUPATION", rf"(?i)\b(?:i'?m|i am|as)\s+(?:an?\s+)(?:[\w\-]+\s+){{0,2}}(?:{JOBS_RE})s?\b", 0.85),
    ("OCCUPATION", rf"(?i)\b(?:{JOBS_RE})s?\b", 0.6),
    ("OCCUPATION", r"(?i)\b(?:my|our)\s+(?:job|career|profession|boss|coworkers?|colleagues?|shift|office|workplace|clients?|patients?|students?)\b", 0.7),
    ("INCOME", r"(?i)(?:[$€£]\s?\d[\d,.]*\s*(?:k|m|thousand|million|grand)?\b|\b\d[\d,.]*\s*(?:k|thousand|grand|dollars|bucks|usd|eur|euros|pounds)\b)(?:\s*(?:a|per|/)\s*(?:year|yr|month|mo|hour|hr|week))?", 0.85),
    ("INCOME", r"(?i)\b(?:my\s+)?(?:salary|income|paycheck|wage|pay|rent|mortgage|student loans?|debt)\b", 0.6),
    ("RELATIONSHIP", r"(?i)\bmy\s+(?:ex[\s-])?(?:wife|husband|girlfriend|boyfriend|fianc[eé]e?|spouse|partner|ex|kids?|children|son|daughter|baby|toddler|newborn)\b", 0.9),
    ("RELATIONSHIP", r"(?i)\b(?:i'?m|i am|got|we got|just got|recently)\s+(?:married|divorced|engaged|single|widowed|separated|a (?:single\s+)?(?:mom|dad|mother|father|parent))\b", 0.9),
    ("RELATIONSHIP", r"(?i)\b(?:my\s+)?(?:marriage|divorce|wedding|anniversary|dating)\b", 0.6),
    ("EDUCATION", rf"(?i)\b(?:my|a|an|the|in|at|from|during|after|finished|finishing|got|earned|doing|doing my|started)\s+(?:my\s+)?(?:\w+\s+)?{DEGREES}\b(?:\s+(?:in|of)\s+[\w ]{{3,30}}?(?=[.,;!?]|$| and | but ))?", 0.8),
    ("EDUCATION", rf"(?i)\b{DEGREES}\s+(?:degree|student|years?|days?|dorm|classes|courses?|thesis|dissertation)\b", 0.85),
    ("BIRTHPLACE", r"(?i)\b(?:i\s+(?:was|am)\s+(?:born|raised|brought up|grew up)\s+(?:and\s+(?:raised|brought up)\s+)?(?:in|at|near|around)\s+(?:the\s+)?[A-Z][\w'\-]+(?:[ ,]+[A-Z][\w'\-]+){0,3})", 0.9),
    ("BIRTHPLACE", r"(?i)\bborn(?:\s+and\s+(?:raised|brought up))?\s+(?:in|at|near)\s+(?:the\s+)?[A-Za-z][\w'\-]+(?:[ ,]+[A-Z][\w'\-]+){0,2}", 0.9),
    ("BIRTHPLACE", r"\b(?:I\s+)?grew up (?:in|near|around) [A-Z][\w'\-]+(?:[ ,]+[A-Z][\w'\-]+){0,3}|\bmy\s+(?:home\s?town|home\s?country|native\s+\w+|birthplace)\b|\bback\s+home\s+in\s+[A-Z][\w'\-]+(?:[ ,]+[A-Z][\w'\-]+){0,3}", 0.9),
]

CITIES = "Accra|Ahmedabad|Algiers|Almaty|Amman|Amsterdam|Athens|Atlanta|Auckland|Austin|Baghdad|Baku|Bangalore|Bangkok|Barcelona|Beijing|Beirut|Belgrade|Berlin|Birmingham|Bogota|Bogotá|Boston|Brisbane|Bristol|Brooklyn|Brussels|Bucharest|Budapest|Cairo|Calgary|Caracas|Casablanca|Chengdu|Chennai|Chicago|Chongqing|Cologne|Colombo|Copenhagen|Dakar|Dallas|Delhi|Denver|Detroit|Dhaka|Doha|Dubai|Dublin|Edinburgh|Florence|Frankfurt|Geneva|Glasgow|Guadalajara|Guangzhou|Hamburg|Hanoi|Havana|Helsinki|Houston|Hyderabad|Istanbul|Jakarta|Jerusalem|Johannesburg|Karachi|Kathmandu|Kiev|Kinshasa|Kolkata|Krakow|Kraków|Kyiv|Kyoto|Lagos|Lahore|Lima|Lisbon|Liverpool|London|Luanda|Lyon|Madrid|Manchester|Manhattan|Manila|Marrakech|Marseille|Melbourne|Miami|Milan|Minsk|Monterrey|Montevideo|Montreal|Montréal|Moscow|Mumbai|Munich|Nairobi|Nanjing|Naples|Nashville|Orlando|Osaka|Oslo|Ottawa|Panama|Paris|Perth|Philadelphia|Phoenix|Pittsburgh|Portland|Porto|Prague|Queens|Quito|Reykjavik|Riga|Riyadh|Rome|Rotterdam|Santiago|Seattle|Seoul|Seville|Shanghai|Shenzhen|Singapore|Sofia|Stockholm|Sydney|São|Taipei|Tallinn|Tashkent|Tbilisi|Tehran|Tianjin|Tokyo|Toronto|Tunis|Turin|Valencia|Vancouver|Venice|Vienna|Vilnius|Warsaw|Wellington|Wuhan|Zagreb|Zurich|Cape Town|Mexico City|San Francisco|Los Angeles|San Diego|Las Vegas|New York|New Orleans|Buenos Aires|Sao Paulo|São Paulo|Tel Aviv|Hong Kong|Kuala Lumpur|Addis Ababa|Rio de Janeiro"
CUSTOM += [
    ("LOCATION", rf"\\b(?:{CITIES})\\b", 0.7),
    ("AGE", r"(?i)\b(?:born\s+(?:in|on)\s+(?:the\s+)?(?:'\d{2}|(?:19|20)\d{2}|\d{2}s)|(?:class|batch)\s+of\s+'?(?:19|20)?\d{2}|(?:turn(?:ing|ed|s)?|hit(?:ting)?|reach(?:ed|ing)?)\s+(?:the\s+big\s+)?(?:\d{2}|[1-9]0)\b|(?:i'?m|i am)\s+(?:in\s+my\s+)?(?:early|mid|late)?\s*(?:[1-9]0'?s|teens|twenties|thirties|forties|fifties|sixties)|(?:my|in\s+my)\s+(?:early|mid|late)[\s-]+(?:[1-9]0'?s|teens|twenties|thirties|forties|fifties|sixties)|\d{2}\s*(?:yo|y/?o|yrs?|yr)\b|(?:my|a)\s+[1-9]0'?s\b|(?:a\s+)?(?:teen(?:ager)?|millennial|gen[\s-]?z|boomer|gen[\s-]?x|senior\s+citizen|retiree|pensioner|middle[\s-]aged)\b|(?:when\s+i\s+was\s+(?:a\s+)?(?:kid|child|teen|little|young))|(?:my|our)\s+(?:retirement|pension|midlife|mid-life|midlife crisis)\b)", 0.85),
    ("BIRTHPLACE", r"\b(?:[Oo]riginally\s+from|[Gg]rew\s+up\s+(?:in|near|around)|[Bb]ack\s+home(?:\s+in)?|[Mm]y\s+hometown(?:\s+of)?|[Ww]here\s+I\s+grew\s+up|[Ii]'?m\s+from|[Ii]\s+come\s+from|[Ii]\s+am\s+from)(?:\s+(?:the\s+)?[A-Z][\w'\-]+(?:[ ,]+[A-Z][\w'\-]+){0,2})?", 0.85),
    ("INCOME", r"(?i)\b(?:six|seven|five)[\s-]figures?\b|\b\d[\d,.]*\s*(?:/|an?\s+|per\s+)(?:hr|hour|yr|year|mo|month)\b|\b(?:payday|pay\s?checks?|broke|afford(?:able)?|budget(?:ing)?|bills|savings|expenses|expensive|pricey|cheap|frugal|wealthy|rich|poor|low[\s-]income|minimum[\s-]wage|tuition|cost\s+of\s+living|salary|salaries|earnings?|raise|promotion|overtime|side\s+hustle|gig)\b", 0.6),
    ("EDUCATION", r"(?i)\b(?:graduat(?:e|ed|ing|ion)|alumn(?:i|us|a)|(?:i\s+)?(?:studied|majored|minored)(?:\s+in\s+[\w ]{3,25}?(?=[.,;!?]|$| and | but | at ))?|degree|thesis|dissertation|semester|campus|lectures?|syllabus|exams?|finals|office\s+hours|student\s+loans?|med\s+school|law\s+school|grad\s+school|boarding\s+school|(?:class|batch)\s+of\s+\d{2,4})\b", 0.7),
]

BASE_ENTITIES = {
    "PERSON": "PERSON", "LOCATION": "LOCATION", "NRP": "NRP", "DATE_TIME": "DATE_TIME",
    "EMAIL_ADDRESS": "EMAIL", "PHONE_NUMBER": "PHONE", "URL": "URL", "ORGANIZATION": "ORG",
}
CUSTOM_ENTITIES = ["AGE", "OCCUPATION", "INCOME", "RELATIONSHIP", "EDUCATION", "BIRTHPLACE"]
ALL_ENTITIES = [*BASE_ENTITIES, *CUSTOM_ENTITIES]
_PLACEHOLDER = {**BASE_ENTITIES, **{e: e for e in CUSTOM_ENTITIES}}
_TOKEN_RE = re.compile(r"<[A-Z_]+>")


def versions() -> dict[str, str]:
    """Versions that must match for the output to be reproducible."""
    from importlib.metadata import version

    import spacy

    out = {p: version(p) for p in ("presidio-analyzer", "presidio-anonymizer", "spacy")}
    try:
        out[MODEL] = version(MODEL.replace("_", "-"))
    except Exception:  # noqa: BLE001
        out[MODEL] = spacy.load(MODEL).meta["version"]
    return out


class Redactor:
    """Replace sensitive spans in text with typed placeholders such as <AGE> or <LOCATION>."""

    def __init__(self, entities: Iterable[str] | None = None, min_score: float = 0.5) -> None:
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerRegistry
        from presidio_analyzer.nlp_engine import NlpEngineProvider
        from presidio_anonymizer import AnonymizerEngine

        nlp = NlpEngineProvider(nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": MODEL}],
            "ner_model_configuration": {"model_to_presidio_entity_mapping": {
                "PERSON": "PERSON", "GPE": "LOCATION", "LOC": "LOCATION", "FAC": "LOCATION",
                "NORP": "NRP", "ORG": "ORGANIZATION", "DATE": "DATE_TIME", "TIME": "DATE_TIME"},
                "low_score_entity_names": ["ORGANIZATION"], "labels_to_ignore": []},
        }).create_engine()
        registry = RecognizerRegistry(supported_languages=["en"])
        registry.load_predefined_recognizers(nlp_engine=nlp, languages=["en"])
        for index, (entity, regex, score) in enumerate(CUSTOM):
            registry.add_recognizer(PatternRecognizer(
                supported_entity=entity, name=f"{entity}_{index}", supported_language="en",
                patterns=[Pattern(f"{entity}_{index}", regex, score)]))
        self.entities = list(entities) if entities is not None else list(ALL_ENTITIES)
        self.min_score = min_score
        self._analyzer = AnalyzerEngine(nlp_engine=nlp, registry=registry, supported_languages=["en"])
        self._anonymizer = AnonymizerEngine()

    def redact(self, text: str) -> tuple[str, dict[str, int]]:
        """Return the redacted text and the number of spans removed per placeholder type."""
        from presidio_anonymizer.entities import OperatorConfig

        results = self._analyzer.analyze(text=text, language="en", entities=self.entities, score_threshold=self.min_score)
        operators = {e: OperatorConfig("replace", {"new_value": f"<{_PLACEHOLDER[e]}>"}) for e in self.entities}
        out = self._anonymizer.anonymize(text=text, analyzer_results=results, operators=operators)
        counts: dict[str, int] = {}
        for item in out.items:
            name = item.entity_type
            counts[_PLACEHOLDER.get(name, name)] = counts.get(_PLACEHOLDER.get(name, name), 0) + 1
        return out.text, counts

    def redact_rows(self, columns: Sequence[str], rows: Sequence[Sequence[Any]],
                    text_columns: Mapping[str, Iterable[str] | None] | Iterable[str]) -> list[tuple]:
        """Redact the named columns of an allowed result. A mapping gives per-column entity lists
        (None means all); a plain list redacts those columns with every entity."""
        spec = dict(text_columns) if isinstance(text_columns, Mapping) else {c: None for c in text_columns}
        redactors = {c: (self if e is None else Redactor(e, self.min_score)) for c, e in spec.items()}
        index = {i: redactors[c] for i, c in enumerate(columns) if c in redactors}
        return [tuple(index[i].redact(v)[0] if i in index and isinstance(v, str) else v for i, v in enumerate(r)) for r in rows]


def placeholder_share(text: str) -> int:
    """Number of placeholders in a redacted text."""
    return len(_TOKEN_RE.findall(text))
