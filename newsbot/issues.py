"""Static pages for back issues: docs/issue01/, docs/issue02/ ... on GitHub Pages.

Each page is the web app (docs/index.html) with two lines added to <head>:
a <base> tag so its links and data files resolve to the site root, and
window.ISSUE so the app shows only that day's stories. One issue = one day
in India time (IST); Issue #001 is 17 Dec 2026, matching docs/index.html.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

FIRST_ISSUE = datetime(2026, 12, 17, tzinfo=timezone.utc)
IST = timedelta(hours=5, minutes=30)
DOCS = Path(__file__).resolve().parent.parent / "docs"


def issue_no(iso: str) -> int:
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return max(1, (t - FIRST_ISSUE + IST).days + 1)


def slug(n: int) -> str:
    return f"issue{n:02d}"


def build(docs: Path = DOCS) -> list[int]:
    """Write one page per issue found in docs/items.json. Returns the issue numbers."""
    template = (docs / "index.html").read_text()
    items = json.loads((docs / "items.json").read_text()) if (docs / "items.json").exists() else []
    nums = sorted({issue_no(i["found"]) for i in items if i.get("found")})
    for n in nums:
        page = template.replace(
            "<head>",
            f'<head>\n<base href="../">\n<script>window.ISSUE = {n};</script>', 1)
        page = page.replace("<title>The Daily Gradient</title>",
                            f"<title>Issue #{n:03d} · The Daily Gradient</title>", 1)
        out = docs / slug(n)
        out.mkdir(exist_ok=True)
        (out / "index.html").write_text(page)
    return nums


if __name__ == "__main__":
    print("built issue pages:", ", ".join(slug(n) for n in build()) or "none")
