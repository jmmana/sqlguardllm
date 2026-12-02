from sqlguardllm.messages import violation
from sqlguardllm.result import ViolationCode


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
