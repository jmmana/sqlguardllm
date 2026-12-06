"""Collect public adoption metrics and render the MkDocs dashboard."""

import argparse
import gzip
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

REPO = "https://github.com/jmmana/sqlguardllm"
API = "https://api.github.com/repos/jmmana/sqlguardllm"
PUBLISHED_HISTORY = "https://jmmana.github.io/sqlguardllm/assets/adoption-history.json"
PYPI_STATS = "https://pypistats.org/api/packages/sqlguardllm/recent"
NUGET_QUERY = "/query?q=packageid%3ASqlGuardLlm&prerelease=true"
NUGET = "https://azuresearch-usnc.nuget.org" + NUGET_QUERY
NUGET_SECONDARY = "https://azuresearch-ussc.nuget.org" + NUGET_QUERY
REGISTRY = (
    "https://registry.modelcontextprotocol.io/v0.1/servers/"
    "io.github.jmmana%2Fsqlguardllm/versions/latest"
)
LISTINGS = {
    "AgentRank": "https://agentrank-ai.com/tool/jmmana--sqlguardllm/",
    "Glama": "https://glama.ai/mcp/servers/jmmana/sqlguardllm",
    "M8ven": "https://m8ven.ai/mcp/jmmana/sqlguardllm",
    "nl2sql.ai": "https://nl2sql.ai/tools/sqlguardllm",
}
LANGCHAIN_CATALOG = "https://docs.langchain.com/oss/python/integrations/providers/all_providers"
VERIFIED_INTEGRATIONS = {
    "Python MCP SDK stdio": f"{REPO}/issues/148",
    "LangChain": f"{REPO}/issues/169",
}
BASELINE = {
    "date": "2026-11-29",
    "stars": 9,
    "forks": 1,
    "contributors": 0,
    "npm": 1347,
    "npm_window": "2026-10-30 to 2026-11-28",
    "pypi": 1592,
    "nuget": None,
    "listings": 2,
    "integrations": None,
}
MILESTONE_DATE = (date.fromisoformat(BASELINE["date"]) + timedelta(days=90)).isoformat()
METRICS = {
    "stars": "Stars",
    "forks": "Forks",
    "contributors": "External contributors",
    "npm": "npm downloads",
    "pypi": "PyPI downloads",
    "nuget": "NuGet downloads",
    "listings": "Public directory listings",
    "integrations": "Verified integrations",
}


def get_json(url):
    headers = {"User-Agent": "SQLGuardLLM-adoption-dashboard"}
    if url.startswith("https://api.github.com/") and (token := os.getenv("GH_TOKEN")):
        headers["Authorization"] = f"Bearer {token}"
    with urlopen(Request(url, headers=headers), timeout=15) as response:
        data = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    return json.loads(data)


def measure(label, read):
    try:
        return read()
    except (URLError, OSError, ValueError, KeyError, TypeError) as error:
        print(f"{label}: unavailable ({type(error).__name__})")
        return None


def external_contributors():
    contributors = set()
    for page in range(1, 11):
        rows = get_json(f"{API}/contributors?per_page=100&page={page}")
        contributors.update(
            row["login"]
            for row in rows
            if row["type"] == "User" and row["login"].casefold() != "jmmana"
        )
        if len(rows) < 100:
            return len(contributors)
    raise ValueError("Contributor pagination limit reached")


def nuget_downloads():
    """Lifetime downloads of the core package.

    NuGet Search runs two regional replicas whose counts can drift apart for days (one stalled at
    497 while nuget.org showed 730). Downloads only grow, so the larger count is the fresher one.
    """
    counts = []
    for source in (NUGET, NUGET_SECONDARY):
        try:
            for package in get_json(source)["data"]:
                if package.get("id", "").casefold() != "sqlguardllm":
                    continue
                downloads = package.get("totalDownloads")
                if type(downloads) is int and downloads >= 0:
                    counts.append(downloads)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    if not counts:
        raise ValueError("Exact package download count unavailable from NuGet Search")
    return max(counts)


def official_listing():
    try:
        entry = get_json(REGISTRY)
    except HTTPError as error:
        if error.code == 404:
            return False
        raise
    return entry["_meta"]["io.modelcontextprotocol.registry/official"]["status"] == "active"


def collect(now):
    end = now.date() - timedelta(days=1)
    start = end - timedelta(days=29)
    repository = measure("GitHub metadata", lambda: get_json(API)) or {}
    active = measure("MCP Registry", official_listing)
    return {
        "date": now.date().isoformat(),
        "stars": repository.get("stargazers_count"),
        "forks": repository.get("forks_count"),
        "contributors": measure("GitHub contributors", external_contributors),
        "npm": measure(
            "npm",
            lambda: get_json(f"https://api.npmjs.org/downloads/point/{start}:{end}/sqlguardllm")[
                "downloads"
            ],
        ),
        "npm_window": f"{start} to {end}",
        "pypi": measure("PyPI", lambda: get_json(PYPI_STATS)["data"]["last_month"]),
        "nuget": measure("NuGet", nuget_downloads),
        "listings": len(LISTINGS) + int(active) if active is not None else None,
        "integrations": len(VERIFIED_INTEGRATIONS),
    }


def format_count(value):
    return "—" if value is None else f"{value:,}"


def milestone_snapshot(history):
    return next((row for row in history if row["date"] >= MILESTONE_DATE), None)


def retain_snapshots(history):
    """Keep the milestone evidence as older daily captures roll off."""
    retained = {row["date"]: row for row in history[-365:]}
    for row in (history[0], milestone_snapshot(history)):
        if row is not None:
            retained[row["date"]] = row
    return [retained[key] for key in sorted(retained)]


def record_snapshot(history, row):
    """Keep successful counts if a later capture on the same date is incomplete."""
    previous = history.get(row["date"], {})
    merged = dict(row)
    for metric in METRICS:
        value = row.get(metric)
        if type(value) is int and value >= 0:
            continue
        prior = previous.get(metric)
        if metric == "npm":
            window = row.get("npm_window")
            if not isinstance(window, str) or not window or window != previous.get("npm_window"):
                prior = None
        merged[metric] = prior if type(prior) is int and prior >= 0 else None
    history[row["date"]] = merged


def load_history(previous, *, restore_published=False):
    """Restore daily captures while keeping the published baseline authoritative."""
    history = {BASELINE["date"]: BASELINE}
    if previous and previous.is_file():
        rows = json.loads(previous.read_text(encoding="utf-8"))
    elif restore_published:
        rows = get_json(PUBLISHED_HISTORY)
    else:
        return history

    if not isinstance(rows, list) or (restore_published and not rows):
        raise ValueError("Adoption history must contain a list of daily captures")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("date"), str):
            raise ValueError("Adoption history contains a capture without a date")
        day = row["date"]
        try:
            canonical = date.fromisoformat(day).isoformat()
        except ValueError as error:
            raise ValueError("Adoption capture dates must use YYYY-MM-DD") from error
        if canonical != day:
            raise ValueError("Adoption capture dates must use YYYY-MM-DD")
        if day > BASELINE["date"]:
            record_snapshot(history, row)
    return history


def render(history):
    newest = history[-1]
    baseline = history[0]
    milestone = milestone_snapshot(history)
    sources = {
        "stars": f"[GitHub repository]({API})",
        "forks": f"[GitHub repository]({API})",
        "contributors": (
            f"[GitHub contributors]({API}/contributors), excluding the maintainer and bots"
        ),
        "npm": (
            "[npm downloads API](https://api.npmjs.org/downloads/point/last-month/sqlguardllm), "
            f"{newest.get('npm_window') or 'window unavailable'}"
        ),
        "pypi": f"[PyPI Stats]({PYPI_STATS}), reported rolling month",
        "nuget": (
            f"[NuGet Search]({NUGET}) and its [second region]({NUGET_SECONDARY}), "
            "the larger lifetime count of the core package"
        ),
        "listings": f"[Distribution tracker]({REPO}/issues/132) and [MCP Registry]({REGISTRY})",
        "integrations": " · ".join(
            f"[{name}]({url})" for name, url in VERIFIED_INTEGRATIONS.items()
        ),
    }
    lines = [
        "# Adoption dashboard",
        "",
        f"Snapshot date **{newest['date']}** (UTC).",
        "Download totals are events recorded by each registry and use different windows.",
        "An em dash indicates unavailable data.",
        "",
        "| Metric | Latest | Source and definition |",
        "| --- | ---: | --- |",
    ]
    lines.extend(
        f"| {label} | {format_count(newest[key])} | {sources[key]} |"
        for key, label in METRICS.items()
    )
    lines.extend(["", "## 90-day comparison", ""])
    if milestone is None:
        lines.append(
            f"Baseline **{baseline['date']}** (UTC). "
            f"Waiting for the first snapshot on or after **{MILESTONE_DATE}** (UTC)."
        )
    else:
        lines.extend(
            [
                f"Baseline **{baseline['date']}** (UTC). "
                f"Milestone snapshot **{milestone['date']}** (UTC), "
                f"the first capture on or after **{MILESTONE_DATE}**.",
                "",
                "| Metric | Baseline | Milestone | Change |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for key, label in METRICS.items():
            old, new = baseline[key], milestone[key]
            change = "—" if old is None or new is None else f"{new - old:+,}"
            lines.append(f"| {label} | {format_count(old)} | {format_count(new)} | {change} |")
        for label, snapshot in (("baseline", baseline), ("milestone", milestone)):
            missing = [name for key, name in METRICS.items() if snapshot[key] is None]
            if missing:
                lines.extend(
                    ["", f"The {label} capture lacks these metrics. {', '.join(missing)}."]
                )
        lines.extend(
            [
                "",
                "The npm download windows are "
                f"{baseline.get('npm_window') or 'unavailable'} for the baseline and "
                f"{milestone.get('npm_window') or 'unavailable'} for the milestone. "
                "PyPI reports a rolling month, and NuGet reports lifetime downloads.",
            ]
        )
    lines.extend(
        [
            "",
            "## Snapshots",
            "",
            "The scheduled Docs workflow keeps the published baseline and carries later "
            "snapshots forward. The public history is used if the previous CI artifact "
            "is unavailable. For captures on the same UTC date, "
            "the latest successful value is kept for "
            "each metric. npm values must also describe the same download window.",
            "",
            "| Date | " + " | ".join(METRICS.values()) + " |",
            "| --- | " + " | ".join(["---:"] * len(METRICS)) + " |",
        ]
    )
    lines.extend(
        f"| {row['date']} | " + " | ".join(format_count(row[key]) for key in METRICS) + " |"
        for row in reversed(history[-16:])
    )
    lines.extend(
        [
            "",
            "## Verification",
            "",
            "Directory counts use the confirmed public listings below and include the official "
            "MCP Registry when its entry is active. See the "
            "[distribution tracker](MCP_DISTRIBUTION.md#distribution-tracker) for dated evidence.",
            "",
            "Confirmed listings: "
            + " · ".join(f"[{name}]({url})" for name, url in LISTINGS.items()),
            "",
            "New snapshots count integrations with recorded end-to-end runtime evidence. "
            "The history keeps the counts recorded on each capture date. "
            "See the [integration guide](INTEGRATIONS.md) for additional recipes.",
            "",
            "## Upstream integration outcomes",
            "",
            f"Track changes in [the upstream adoption epic]({REPO}/issues/164).",
            "",
            "| Project | Status | Evidence |",
            "| --- | --- | --- |",
            "| mcp-alchemy | Proposed, awaiting maintainer response | "
            "[Upstream issue](https://github.com/runekaagaard/mcp-alchemy/issues/44) |",
            "| Agno | Contribution inquiry, awaiting maintainer response | "
            "[Upstream comment](https://github.com/agno-agi/agno/issues/8643"
            "#issuecomment-7288071144) |",
            "| LangChain | Package installation and runtime verified. "
            "Provider listing verified on December 3, 2026 | "
            f"[Provider catalog]({LANGCHAIN_CATALOG}) · "
            f"[Installation and runtime evidence]({VERIFIED_INTEGRATIONS['LangChain']}) |",
            "| CrewAI | Dependency resolution passed, upstream contribution pending | "
            f"[Compatibility CI]({REPO}/actions/runs/46486253354) |",
            "| pandas-ai | Dependency conflict blocks adoption | "
            "[Compatibility notes](COMPATIBILITY.md) |",
            "",
            "[Download snapshot history](assets/adoption-history.json) · "
            f"[Adoption tracking issue]({REPO}/issues/147)",
        ]
    )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path)
    parser.add_argument(
        "--restore-published",
        action="store_true",
        help="use the published history if the previous artifact is unavailable",
    )
    parser.add_argument(
        "--offline", action="store_true", help="Render without collecting live metrics"
    )
    args = parser.parse_args()
    history = load_history(args.previous, restore_published=args.restore_published)
    if not args.offline:
        row = collect(datetime.now(timezone.utc))
        if row["date"] > BASELINE["date"]:
            record_snapshot(history, row)
    snapshots = retain_snapshots([history[key] for key in sorted(history)])
    Path("docs/assets/adoption-history.json").write_text(
        json.dumps(snapshots, indent=2) + "\n", encoding="utf-8"
    )
    Path("docs/adoption.md").write_text(render(snapshots), encoding="utf-8")


if __name__ == "__main__":
    main()
