"""Rewrite links that leave docs/ (../examples/x.py) to GitHub, and fix relative HTML image paths for directory URLs."""

import re

BASE = "https://github.com/jmmana/sqlguardllm/blob/main/"
LINK = re.compile(r"\]\(\.\./([^)#\s]+)(#[^)\s]*)?\)")
HTML_ASSET = re.compile(r'\b(src|srcset)="(?![a-z]+:|/|#)([^"]+)"')


def raise_html_assets(markdown: str) -> str:
    """Add one ../ to relative src/srcset paths in raw HTML, since a page.md is served at page/ (markdown links are fixed by MkDocs itself)."""
    return HTML_ASSET.sub(lambda m: f'{m.group(1)}="../{m.group(2)}"', markdown)


def on_page_markdown(markdown, page, config, files):
    if not page.file.name == "index" and config.get("use_directory_urls", True):
        markdown = raise_html_assets(markdown)
    if page.file.src_uri.startswith("es/"):
        return markdown
    return LINK.sub(lambda m: f"]({BASE}{m.group(1)}{m.group(2) or ''})", markdown)
