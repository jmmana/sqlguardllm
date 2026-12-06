import runpy
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).parents[1] / "scripts" / "total_downloads.py"


def load() -> dict[str, Any]:
    return runpy.run_path(str(SCRIPT))


def test_merge_never_goes_backwards() -> None:
    merge = load()["merge"]
    old = {"pypi": 7000, "npm": 1900, "nuget": 500}
    fresh = {"pypi": None, "npm": 1867, "nuget": 600}  # pypi down, npm lower, nuget higher
    assert merge(old, fresh) == {"pypi": 7000, "npm": 1900, "nuget": 600}


def test_merge_ignores_invalid_counts_and_missing_sources() -> None:
    merge = load()["merge"]
    assert merge({"pypi": True, "npm": -5, "nuget": "9"}, {}) == {"pypi": 0, "npm": 0, "nuget": 0}


def test_badge_is_a_shields_endpoint_with_the_sum() -> None:
    badge = load()["badge"]
    data = badge(6937 + 1867 + 497)
    assert data["schemaVersion"] == 1
    assert data["label"] == "total downloads"
    assert data["message"] == "9,301"


def test_pepy_total_reads_the_json_ld_value(monkeypatch: Any) -> None:
    namespace = load()
    html = b'{"name":"Total downloads","value":6937},"about":{}'

    class Response:
        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def read(self) -> bytes:
            return html

    monkeypatch.setitem(namespace["pepy_total"].__globals__, "urlopen", lambda *a, **k: Response())
    assert namespace["pepy_total"]() == 6937


def test_main_survives_every_source_being_down(monkeypatch: Any, tmp_path: Path) -> None:
    namespace = load()
    (tmp_path / "total-downloads-sources.json").write_text(
        '{"sources": {"pypi": 10, "npm": 5, "nuget": 1}}', encoding="utf-8"
    )

    def down(*args: object, **kwargs: object) -> None:
        raise OSError("offline")

    main = namespace["main"]
    monkeypatch.setitem(main.__globals__, "get_json", down)
    monkeypatch.setitem(main.__globals__, "urlopen", down)
    monkeypatch.setitem(main.__globals__, "nuget_downloads", down)
    monkeypatch.setattr("sys.argv", ["total_downloads.py", "--out-dir", str(tmp_path)])
    main()
    assert '"message": "16"' in (tmp_path / "total-downloads.json").read_text(encoding="utf-8")
    assert ">16<" in (tmp_path / "total-dark.svg").read_text(encoding="utf-8")
