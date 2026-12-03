"""Docs must not call shipped features unreleased."""

from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"


def test_docs_have_no_unreleased_markers() -> None:
    found = [
        str(path.relative_to(DOCS))
        for path in DOCS.rglob("*.md")
        if "unreleased" in path.read_text(encoding="utf-8").lower()
    ]
    assert found == []
