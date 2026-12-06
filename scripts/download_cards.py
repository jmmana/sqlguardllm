"""Draw the README download cards: a total pill and one card per registry, as plain SVG.

Every card comes in a light and a dark theme (the README picks one with ``<picture>``) and in
English and Spanish. The SVGs carry no timestamp, so they only change when a count changes.
"""

from pathlib import Path
from xml.sax.saxutils import escape

THEMES = ("light", "dark")
LANGS = ("en", "es")
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"

# Brand marks from Simple Icons (CC0), drawn on a 24x24 grid.
ICONS = {
    # https://github.com/simple-icons/simple-icons/blob/develop/icons/python.svg
    "pypi": (
        "M14.25.18l.9.2.73.26.59.3.45.32.34.34.25.34.16.33.1.3.04.26.02.2-.01.13V8.5l-.05.63-.13."
        "55-.21.46-.26.38-.3.31-.33.25-.35.19-.35.14-.33.1-.3.07-.26.04-.21.02H8.77l-.69.05-.59.1"
        "4-.5.22-.41.27-.33.32-.27.35-.2.36-.15.37-.1.35-.07.32-.04.27-.02.21v3.06H3.17l-.21-.03-"
        ".28-.07-.32-.12-.35-.18-.36-.26-.36-.36-.35-.46-.32-.59-.28-.73-.21-.88-.14-1.05-.05-1.2"
        "3.06-1.22.16-1.04.24-.87.32-.71.36-.57.4-.44.42-.33.42-.24.4-.16.36-.1.32-.05.24-.01h.16"
        "l.06.01h8.16v-.83H6.18l-.01-2.75-.02-.37.05-.34.11-.31.17-.28.25-.26.31-.23.38-.2.44-.18"
        ".51-.15.58-.12.64-.1.71-.06.77-.04.84-.02 1.27.05zm-6.3 1.98l-.23.33-.08.41.08.41.23.34."
        "33.22.41.09.41-.09.33-.22.23-.34.08-.41-.08-.41-.23-.33-.33-.22-.41-.09-.41.09zm13.09 3."
        "95l.28.06.32.12.35.18.36.27.36.35.35.47.32.59.28.73.21.88.14 1.04.05 1.23-.06 1.23-.16 1"
        ".04-.24.86-.32.71-.36.57-.4.45-.42.33-.42.24-.4.16-.36.09-.32.05-.24.02-.16-.01h-8.22v.8"
        "2h5.84l.01 2.76.02.36-.05.34-.11.31-.17.29-.25.25-.31.24-.38.2-.44.17-.51.15-.58.13-.64."
        "09-.71.07-.77.04-.84.01-1.27-.04-1.07-.14-.9-.2-.73-.25-.59-.3-.45-.33-.34-.34-.25-.34-."
        "16-.33-.1-.3-.04-.25-.02-.2.01-.13v-5.34l.05-.64.13-.54.21-.46.26-.38.3-.32.33-.24.35-.2"
        ".35-.14.33-.1.3-.06.26-.04.21-.02.13-.01h5.84l.69-.05.59-.14.5-.21.41-.28.33-.32.27-.35."
        "2-.36.15-.36.1-.35.07-.32.04-.28.02-.21V6.07h2.09l.14.01zm-6.47 14.25l-.23.33-.08.41.08."
        "41.23.33.33.23.41.08.41-.08.33-.23.23-.33.08-.41-.08-.41-.23-.33-.33-.23-.41-.08-.41.08z"
    ),
    # https://github.com/simple-icons/simple-icons/blob/develop/icons/npm.svg
    "npm": (
        "M1.763 0C.786 0 0 .786 0 1.763v20.474C0 23.214.786 24 1.763 24h20.474c.977 0 1.763-.786 "
        "1.763-1.763V1.763C24 .786 23.214 0 22.237 0zM5.13 5.323l13.837.019-.009 13.836h-3.464l.0"
        "1-10.382h-3.456L12.04 19.17H5.113z"
    ),
    # https://github.com/simple-icons/simple-icons/blob/develop/icons/nuget.svg
    "nuget": (
        "M1.998.342a1.997 1.997 0 1 0 0 3.995 1.997 1.997 0 0 0 0-3.995zm9.18 4.34a6.156 6.156 0 "
        "0 0-6.153 6.155v6.667c0 3.4 2.756 6.154 6.154 6.154h6.667c3.4 0 6.154-2.755 6.154-6.154v"
        "-6.667a6.154 6.154 0 0 0-6.154-6.155zm-1.477 2.8a2.496 2.496 0 1 1 0 4.993 2.496 2.496 0"
        " 0 1 0-4.993zm7.968 6.16a3.996 3.996 0 1 1-.002 7.992 3.996 3.996 0 0 1 .002-7.992z"
    ),
}
NAMES = {"pypi": "PyPI", "npm": "npm", "nuget": "NuGet"}
WORDS = {
    "en": {"downloads": "downloads", "total": "total downloads"},
    "es": {"downloads": "descargas", "total": "descargas totales"},
}
# Number gradients per registry: brighter on dark, deeper on light (large text, >= 3:1 on white).
NUMBER = {
    "dark": {
        "pypi": ("#2dd4bf", "#34d399"),
        "npm": ("#f87171", "#fb7185"),
        "nuget": ("#38bdf8", "#60a5fa"),
    },
    "light": {
        "pypi": ("#0d9488", "#059669"),
        "npm": ("#dc2626", "#e11d48"),
        "nuget": ("#0369a1", "#2563eb"),
    },
}
CARD = {
    "dark": {"bg": ("#10201f", "#0b1315"), "text": "#e2e8f0", "icon": "#ffffff"},
    "light": {"bg": ("#ffffff", "#f1faf8"), "text": "#334155", "icon": "#0f172a"},
}
GLOW = {"dark": ".55", "light": ".35"}
PILL = {
    "dark": {"bg": "#11171d", "stroke": "#475569", "text": "#e5e7eb"},
    "light": {"bg": "#ffffff", "stroke": "#cbd5e1", "text": "#334155"},
}


def short(count):
    """Exact below 100,000 so the card matches the registry page; compact (rounded down) above."""
    if count < 100_000:
        return f"{count:,}"
    if count < 1_000_000:
        return f"{count // 1000}K"
    return f"{count // 100_000 / 10:g}M"


def _gradient(gid, colors, vertical=False):
    x2, y2 = ("0", "1") if vertical else ("1", "0")
    start, end = colors
    return (
        f'<linearGradient id="{gid}" x1="0" y1="0" x2="{x2}" y2="{y2}">'
        f'<stop offset="0" stop-color="{start}"/><stop offset="1" stop-color="{end}"/>'
        "</linearGradient>"
    )


def card(source, count, theme="dark", lang="en"):
    """One registry card: icon, two-line label, divider and the count."""
    colors, words = CARD[theme], WORDS[lang]
    value = short(count)
    name = NAMES[source]
    label = (
        (name.upper(), words["downloads"].upper())
        if lang == "en"
        else (words["downloads"].upper(), name.upper())
    )
    title = escape(
        f"{name} {words['downloads']}: {value}"
        if lang == "en"
        else f"{words['downloads'].capitalize()} de {name}: {value}"
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="264" height="76" viewBox="0 0 264 76" '
        f'role="img" aria-label="{title}">'
        f"<title>{title}</title>"
        f"<defs>{_gradient('bg', colors['bg'], vertical=True)}"
        f"{_gradient('num', NUMBER[theme][source])}</defs>"
        '<filter id="glow" x="-10%" y="-20%" width="120%" height="140%">'
        '<feGaussianBlur stdDeviation="2.4"/></filter>'
        f"<style>text{{font-family:{FONT}}}</style>"
        '<rect x="6.5" y="4.5" width="251" height="67" rx="14" fill="none" stroke="#14b8a6" '
        f'stroke-opacity="{GLOW[theme]}" stroke-width="3" filter="url(#glow)"/>'
        '<rect x="6.5" y="4.5" width="251" height="67" rx="14" fill="url(#bg)" stroke="#14b8a6" '
        'stroke-opacity=".6"/>'
        f'<path d="{ICONS[source]}" transform="translate(22 25) scale(1.0833)" '
        f'fill="{colors["icon"]}"/>'
        f'<text x="60" y="34.5" font-size="10.5" font-weight="600" letter-spacing=".7" '
        f'fill="{colors["text"]}">{label[0]}</text>'
        f'<text x="60" y="49.5" font-size="10.5" font-weight="600" letter-spacing=".7" '
        f'fill="{colors["text"]}">{label[1]}</text>'
        f'<line x1="146.5" y1="22" x2="146.5" y2="54" stroke="#94a3b8" '
        'stroke-opacity=".4"/>'
        '<text x="202" y="48" text-anchor="middle" font-size="27" font-weight="800" '
        f'fill="url(#num)">{value}</text>'
        "</svg>\n"
    )


def total_pill(total, theme="dark", lang="en"):
    """The total: a letter-spaced label with the sum in a blue pill on its right."""
    colors = PILL[theme]
    label = WORDS[lang]["total"].upper()
    value = f"{total:,}"
    left = round(len(label) * 10.1) + 36  # label column, sized for the system UI font
    right = max(104, len(value) * 11 + 40)
    width = left + right + 6
    title = escape(f"{WORDS[lang]['total'].capitalize()}: {value}")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="44" '
        f'viewBox="0 0 {width} 44" role="img" aria-label="{title}">'
        f"<title>{title}</title>"
        f"<defs>{_gradient('val', ('#2563eb', '#3b82f6'))}</defs>"
        f"<style>text{{font-family:{FONT}}}</style>"
        f'<rect x="3.5" y="3.5" width="{width - 7}" height="37" rx="18.5" fill="{colors["bg"]}" '
        f'stroke="{colors["stroke"]}"/>'
        f'<text x="{3 + left / 2}" y="26.5" text-anchor="middle" font-size="12" font-weight="600" '
        f'letter-spacing="2.2" fill="{colors["text"]}">{label}</text>'
        f'<rect x="{3 + left}" y="3" width="{right}" height="38" rx="19" fill="url(#val)"/>'
        f'<text x="{3 + left + right / 2}" y="28.5" text-anchor="middle" font-size="18" '
        f'font-weight="800" fill="#ffffff">{value}</text>'
        "</svg>\n"
    )


def file_name(kind, theme, lang):
    """``pypi-dark.svg`` for English, ``pypi-dark-es.svg`` for Spanish."""
    return f"{kind}-{theme}{'' if lang == 'en' else '-' + lang}.svg"


def write_cards(out_dir, sources):
    """Write the total pill and the three registry cards in every theme and language."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    total = sum(sources.values())
    for theme in THEMES:
        for lang in LANGS:
            (out_dir / file_name("total", theme, lang)).write_text(
                total_pill(total, theme, lang), encoding="utf-8"
            )
            for source in NAMES:
                (out_dir / file_name(source, theme, lang)).write_text(
                    card(source, sources[source], theme, lang), encoding="utf-8"
                )
