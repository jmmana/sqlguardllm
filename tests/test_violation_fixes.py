import json
from pathlib import Path

from sqlguardllm import Guard, Policy
from sqlguardllm.messages import violation
from sqlguardllm.result import ViolationCode
from sqlguardllm.server import result_to_dict


def test_fix_text_is_localized_and_independent_of_details() -> None:
    for code in ViolationCode:
        english = violation(code).fix
        spanish = violation(code, language="es").fix
        assert (english is None) == (spanish is None)
        for language, fix in (("en", english), ("es", spanish)):
            assert violation(code, "synthetic_private_value", language).fix == fix

    assert (
        violation(ViolationCode.HIDDEN_COLUMN).fix
        != violation(ViolationCode.HIDDEN_COLUMN, language="es").fix
    )
    assert violation(ViolationCode.AUDIT_FAILURE).fix is None


def test_corpus_hints_depend_only_on_language_and_violation_code() -> None:
    corpus = json.loads(
        (Path(__file__).parents[1] / "conformance" / "cases.json").read_text(encoding="utf-8")
    )
    for language in ("en", "es"):
        reference = {code.value: violation(code, language=language).fix for code in ViolationCode}
        checked = 0
        for group in corpus["groups"]:
            guard = Guard(Policy.from_dict(group["policy"]), language=language)
            for case in group["cases"]:
                wire = result_to_dict(guard.check(case["sql"], case["context"]))
                for item in wire["violations"]:
                    expected = reference[item["code"]]
                    assert item.get("fix") == expected, (case["id"], item["code"], language)
                    assert ("fix" in item) == (expected is not None)
                    checked += expected is not None
        assert checked > 0


def test_actionable_remediations_are_available_in_both_languages() -> None:
    for code in (
        ViolationCode.WRITE_OPERATION,
        ViolationCode.ROW_LOCK,
        ViolationCode.DENIED_FUNCTION,
        ViolationCode.AGGREGATE_REQUIRED,
        ViolationCode.MISSING_CONTEXT,
        ViolationCode.INVALID_CONTEXT,
        ViolationCode.WRITE_COLUMN_NOT_ALLOWED,
        ViolationCode.MISSING_WHERE,
        ViolationCode.TOO_MANY_ROWS,
        ViolationCode.PROCEDURE_PARAM_INVALID,
    ):
        english = violation(code, "private-policy-value").fix
        spanish = violation(code, "private-policy-value", "es").fix
        assert english and spanish and english != spanish
        assert "private-policy-value" not in english
        assert "private-policy-value" not in spanish


def test_policy_denials_without_a_safe_retry_have_no_hint() -> None:
    for code in (
        ViolationCode.AUDIT_FAILURE,
        ViolationCode.TAINTED_SESSION,
        ViolationCode.WRITE_NOT_ALLOWED,
        ViolationCode.PROCEDURE_NOT_ALLOWED,
    ):
        assert violation(code).fix is None
        assert violation(code, language="es").fix is None
