"""Extra detail for each story's popup: a short explainer and key points.

Written by Claude from the article's own text (fetched from the publisher), the feed summary and
the title. Only facts in that material; if the material is thin, fewer points.
"""
from __future__ import annotations

from .scoring import ask
from .sources import page_text

SCHEMA = {
    "type": "object",
    "properties": {"results": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "i": {"type": "integer"},
            "details": {"type": "string"},
            "points": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["i", "details", "points"],
        "additionalProperties": False,
    }}},
    "required": ["results"],
    "additionalProperties": False,
}

SYSTEM = """You write the detail panel for stories in a calm, factual tech newspaper read by an AI engineer
in India. For each numbered story, using ONLY the material given:
- details: 40 to 80 words in plain language: what happened, who is involved, what changes, and
  any dates, versions, prices or numbers given. Do not repeat the headline word for word.
- points: 2 to 4 key points, each at most 20 words: concrete facts, numbers, availability, or
  what the reader should check or do. No opinions, no hype.
If the material is thin, write a shorter details line and fewer points. Never invent facts."""


def enrich(entries: list[dict], cfg: dict, limit: int = 12) -> int:
    """Fill "details" and "points" on up to `limit` stories that lack them (newest first)."""
    todo = [e for e in entries if not e.get("points_tried") and not e.get("article")]
    todo = sorted(todo, key=lambda e: e.get("found") or "", reverse=True)[:limit]
    if not todo:
        return 0
    blocks = []
    for n, e in enumerate(todo):
        e["points_tried"] = True
        text = page_text(e.get("url") or "", 3000)
        blocks.append(f"[{n}] {e.get('title')}\nSource: {e.get('source')}\nSummary: {e.get('summary') or ''}\n"
                      f"Why it matters (editor): {e.get('why_it_matters') or ''}\nArticle text: {text or '(not available)'}")
    try:
        out = ask(SYSTEM, f"Write the detail panel for these {len(todo)} stories:\n\n" + "\n\n".join(blocks), SCHEMA, cfg)
    except RuntimeError as exc:
        print(f"enrich skipped: {exc}")
        for e in todo:
            e.pop("points_tried", None)  # try again next run
        return 0
    done = 0
    for r in out.get("results", []):
        if 0 <= r.get("i", -1) < len(todo):
            e = todo[r["i"]]
            e["details"] = (r.get("details") or "").strip()
            e["points"] = [p.strip() for p in r.get("points") or [] if p.strip()][:4]
            done += 1
    print(f"enriched {done} stories with details")
    return done
