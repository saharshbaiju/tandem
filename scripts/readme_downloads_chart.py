#!/usr/bin/env python3
"""Draw the README's downloads chart from GitHub's release download counts.

GitHub keeps only the current total for each release asset, not a history,
so the chart shows downloads per version (0.3, 0.4, ...): every release of a
minor version, betas included, added together. Checksum files are left out:
fetching them isn't a download. It writes a dark and a light
SVG for the README's <picture> element.

    python3 scripts/readme_downloads_chart.py            # anonymous API call
    GITHUB_TOKEN=... python3 scripts/readme_downloads_chart.py

No third-party packages. Run from anywhere; paths are relative to the repo.
"""

import json
import os
import re
import urllib.request
from pathlib import Path

REPO = "saharshbaiju/tandem"
OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "media"

# Chart geometry, in SVG units. The README shows it at its natural width.
WIDTH, HEIGHT = 840, 300
PAD_LEFT, PAD_RIGHT, PAD_TOP, PAD_BOTTOM = 24, 24, 78, 44
BAR_GAP = 0.28  # share of each slot left empty between bars

THEMES = {
    # GitHub's own text colours, so the chart sits in the page like text.
    "dark": {"ink": "#f0f6fc", "muted": "#9198a1", "bar": "#f0f6fc", "rule": "#3d444d"},
    "light": {"ink": "#1f2328", "muted": "#59636e", "bar": "#1f2328", "rule": "#d1d9e0"},
}
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, sans-serif"


def fetch_releases() -> list[dict]:
    """Every release of the repo, newest first (all pages)."""
    releases, page = [], 1
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "tandem-readme-chart"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    while True:
        url = f"https://api.github.com/repos/{REPO}/releases?per_page=100&page={page}"
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers)) as response:
            batch = json.load(response)
        if not batch:
            return releases
        releases += batch
        page += 1


def is_download(asset_name: str) -> bool:
    """True for the app and the Linux package; checksum files aren't downloads."""
    return not re.search(r"SHA\d*SUMS|\.sha\d+$|\.sig$|\.asc$", asset_name, re.IGNORECASE)


def downloads_by_version(releases: list[dict]) -> list[tuple[str, int]]:
    """[("0.3", n), ("0.4", n), ...] in version order."""
    totals: dict[tuple[int, int], int] = {}
    for release in releases:
        match = re.match(r"v?(\d+)\.(\d+)", release["tag_name"])
        if not match:
            continue
        version = (int(match[1]), int(match[2]))
        totals[version] = totals.get(version, 0) + sum(
            a["download_count"] for a in release["assets"] if is_download(a["name"]))
    return [(f"{major}.{minor}", totals[(major, minor)]) for major, minor in sorted(totals)]


def render(bars: list[tuple[str, int]], theme: dict) -> str:
    total = sum(count for _, count in bars)
    peak = max(count for _, count in bars) or 1
    plot_w = WIDTH - PAD_LEFT - PAD_RIGHT
    plot_h = HEIGHT - PAD_TOP - PAD_BOTTOM
    slot = plot_w / len(bars)
    bar_w = slot * (1 - BAR_GAP)
    base_y = PAD_TOP + plot_h

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'font-family="{FONT}" role="img" aria-label="Tandem downloads by version, {total:,} in all">',
        f'<text x="{PAD_LEFT}" y="34" font-size="26" font-weight="700" fill="{theme["ink"]}">{total:,} downloads</text>',
        f'<text x="{PAD_LEFT}" y="56" font-size="14" fill="{theme["muted"]}">by version, from GitHub Releases</text>',
        f'<line x1="{PAD_LEFT}" x2="{WIDTH - PAD_RIGHT}" y1="{base_y}" y2="{base_y}" stroke="{theme["rule"]}"/>',
    ]
    for i, (version, count) in enumerate(bars):
        h = max(2, plot_h * count / peak) if count else 0
        x = PAD_LEFT + i * slot + (slot - bar_w) / 2
        cx = x + bar_w / 2
        parts.append(f'<rect x="{x:.1f}" y="{base_y - h:.1f}" width="{bar_w:.1f}" height="{h:.1f}" rx="2" fill="{theme["bar"]}"/>')
        parts.append(f'<text x="{cx:.1f}" y="{base_y - h - 8:.1f}" font-size="13" text-anchor="middle" fill="{theme["ink"]}">{count:,}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{base_y + 24}" font-size="13" text-anchor="middle" fill="{theme["muted"]}">{version}</text>')
    parts.append("</svg>\n")
    return "\n".join(parts)


def main() -> None:
    bars = downloads_by_version(fetch_releases())
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, theme in THEMES.items():
        (OUT_DIR / f"downloads-{name}.svg").write_text(render(bars, theme))
    print(", ".join(f"{v}: {n}" for v, n in bars), "| total", sum(n for _, n in bars))


if __name__ == "__main__":
    main()
