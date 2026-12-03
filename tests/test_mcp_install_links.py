from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]


def test_readme_editor_buttons_agree_on_a_pinned_demo_install() -> None:
    pins = set()
    for name in ("README.md", "README.es.md"):
        readme = (ROOT / name).read_text(encoding="utf-8")
        cursor_links = re.findall(r"\]\((https://cursor\.com/en/install-mcp\?[^\s)]+)\)", readme)
        vscode_links = re.findall(r"\]\((https://vscode\.dev/redirect\?[^\s)]+)\)", readme)
        assert len(cursor_links) == len(vscode_links) == 1, name

        cursor_query = parse_qs(urlsplit(cursor_links[0]).query)
        assert cursor_query["name"] == ["sqlguardllm-demo"], name
        [encoded] = cursor_query["config"]
        cursor = json.loads(base64.b64decode(encoded, validate=True))

        [redirect] = parse_qs(urlsplit(vscode_links[0]).query)["url"]
        target = urlsplit(redirect)
        assert (target.scheme, target.path) == ("vscode", "mcp/install"), name
        vscode = json.loads(unquote(target.query))
        assert vscode.pop("name") == "sqlguardllm-demo", name
        assert cursor == vscode, name

        assert cursor["command"] == "uvx", name
        flag, package, executable, action, demo = cursor["args"]
        assert (flag, executable, action, demo) == ("--from", "sqlguardllm", "mcp", "--demo"), name
        requirement = Requirement(package)
        assert requirement.name == "sqlguardllm" and requirement.extras == {"mcp"}, name
        assert requirement.url is None and requirement.marker is None, name
        [specifier] = requirement.specifier
        assert specifier.operator == "==", name
        pins.add(Version(specifier.version))

    assert len(pins) == 1, "English and Spanish buttons must install the same release"
