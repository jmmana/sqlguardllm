"""Sum the lifetime downloads of PyPI, npm and NuGet and draw the README download cards.

``.github/workflows/download-cards.yml`` runs this every hour and publishes the output to the
``badges`` branch, where the README reads the cards from. The docs build also runs it so the site
keeps ``assets/total-downloads.json``, a shields.io endpoint. Totals only grow: each source keeps
the larger of the fresh count and the last known one, so a registry that is down for a day never
makes a card go backwards.
"""

import argparse
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adoption_snapshot import get_json, measure, nuget_downloads
from download_cards import write_cards

PEPY_PAGE = "https://pepy.tech/projects/sqlguardllm"
PUBLISHED = (
    "https://raw.githubusercontent.com/jmmana/sqlguardllm/badges/total-downloads-sources.json",
    "https://jmmana.github.io/sqlguardllm/assets/total-downloads-sources.json",
)
FIRST_DAY = "2026-01-01"  # before the first release, so npm counts everything
SOURCES = ("pypi", "npm", "nuget")
BADGE_COLOR = "3B82F6"


def pepy_total():
    """Lifetime PyPI downloads, mirrors and CI included, as pepy.tech shows them."""
    request = Request(PEPY_PAGE, headers={"User-Agent": "SQLGuardLLM-total-downloads"})
    with urlopen(request, timeout=20) as response:
        html = response.read().decode("utf-8", "replace")
    match = re.search(r'"name":\s*"Total downloads",\s*"value":\s*(\d+)', html)
    if match is None:
        raise ValueError("pepy total not found")
    return int(match.group(1))


def npm_total(today):
    """Lifetime npm downloads. The API refuses ranges over 18 months, so sum one year at a time."""
    total, start, end = 0, date.fromisoformat(FIRST_DAY), date.fromisoformat(today)
    while start <= end:
        stop = min(start.replace(year=start.year + 1) - timedelta(days=1), end)
        total += get_json(f"https://api.npmjs.org/downloads/point/{start}:{stop}/sqlguardllm")[
            "downloads"
        ]
        start = stop + timedelta(days=1)
    return total


def collect(today):
    return {
        "pypi": measure("PyPI (pepy)", pepy_total),
        "npm": measure("npm", lambda: npm_total(today)),
        "nuget": measure("NuGet", nuget_downloads),
    }


def valid(value):
    return type(value) is int and value >= 0


def merge(*counts):
    """Per source, the largest valid count seen (0 when none)."""
    return {
        source: max((c[source] for c in counts if valid(c.get(source))), default=0)
        for source in SOURCES
    }


def badge(total):
    return {
        "schemaVersion": 1,
        "label": "total downloads",
        "message": f"{total:,}",
        "color": BADGE_COLOR,
        "cacheSeconds": 3600,
    }


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=Path("docs/assets"))
    args = parser.parse_args()
    today = date.today().isoformat()
    committed = read_json(args.out_dir / "total-downloads-sources.json").get("sources", {})
    published = [
        (measure("published totals", lambda url=url: get_json(url)) or {}).get("sources", {})
        for url in PUBLISHED
    ]
    sources = merge(committed, *published, collect(today))
    total = sum(sources.values())
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "total-downloads.json").write_text(
        json.dumps(badge(total), indent=2) + "\n", encoding="utf-8"
    )
    (args.out_dir / "total-downloads-sources.json").write_text(
        json.dumps({"date": today, "total": total, "sources": sources}, indent=2) + "\n",
        encoding="utf-8",
    )
    write_cards(args.out_dir, sources)
    print(f"total downloads: {total:,} ({sources})")


if __name__ == "__main__":
    main()
