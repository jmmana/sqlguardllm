import runpy
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).parents[1] / "scripts"
SVG = "{http://www.w3.org/2000/svg}"


def load() -> dict[str, Any]:
    return runpy.run_path(str(SCRIPTS / "download_cards.py"))


@pytest.mark.parametrize(
    ("count", "text"),
    [
        (0, "0"),
        (730, "730"),
        (7903, "7,903"),
        (99_999, "99,999"),
        (100_000, "100K"),
        (123_999, "123K"),
        (1_299_999, "1.2M"),
        (2_000_000, "2M"),
    ],
)
def test_short_is_exact_below_100k_and_never_rounds_up(count: int, text: str) -> None:
    assert load()["short"](count) == text


def test_card_is_valid_svg_with_an_accessible_label() -> None:
    svg = load()["card"]("nuget", 730, "dark", "en")
    root = ET.fromstring(svg)
    assert root.tag == f"{SVG}svg"
    assert root.get("aria-label") == "NuGet downloads: 730"
    texts = [t.text for t in root.iter(f"{SVG}text")]
    assert texts == ["NUGET", "DOWNLOADS", "730"]


def test_spanish_card_reads_descargas_first() -> None:
    root = ET.fromstring(load()["card"]("pypi", 7903, "light", "es"))
    assert root.get("aria-label") == "Descargas de PyPI: 7,903"
    assert [t.text for t in root.iter(f"{SVG}text")] == ["DESCARGAS", "PYPI", "7,903"]


def test_themes_differ_only_in_colors() -> None:
    card = load()["card"]
    dark, light = card("npm", 2134, "dark"), card("npm", 2134, "light")
    assert dark != light
    assert [t.text for t in ET.fromstring(dark).iter(f"{SVG}text")] == [
        t.text for t in ET.fromstring(light).iter(f"{SVG}text")
    ]


def test_total_pill_grows_with_the_number() -> None:
    pill = load()["total_pill"]
    small = ET.fromstring(pill(16, "dark", "en"))
    large = ET.fromstring(pill(1_234_567, "dark", "en"))
    assert small.get("aria-label") == "Total downloads: 16"
    assert int(large.get("width", "0")) > int(small.get("width", "0"))


def test_write_cards_writes_every_theme_and_language(tmp_path: Path) -> None:
    load()["write_cards"](tmp_path, {"pypi": 7903, "npm": 2134, "nuget": 730})
    names = sorted(p.name for p in tmp_path.iterdir())
    assert len(names) == 16
    assert "total-dark.svg" in names and "nuget-light-es.svg" in names
    for path in tmp_path.iterdir():
        ET.parse(path)  # every file is well-formed XML
    assert ">10,767<" in (tmp_path / "total-light-es.svg").read_text(encoding="utf-8")


def test_npm_total_sums_one_year_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    sys.path.insert(0, str(SCRIPTS))
    npm_total = runpy.run_path(str(SCRIPTS / "total_downloads.py"))["npm_total"]
    urls: list[str] = []

    def get_json(url: str) -> dict[str, int]:
        urls.append(url)
        return {"downloads": 100}

    monkeypatch.setitem(npm_total.__globals__, "get_json", get_json)
    assert npm_total("2027-08-10") == 200
    assert [u.rsplit("/", 2)[1] for u in urls] == [
        "2026-01-01:2026-12-31",
        "2027-01-01:2027-08-10",
    ]
