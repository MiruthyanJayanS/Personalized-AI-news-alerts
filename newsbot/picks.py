"""Today's picks, chosen once per IST day: Tool of the Day and Paper of the Day.

Tool: one new tool, library or model from the last 3 days of stories that an engineer can try in
about 10 minutes, with how to try it (taken from the article, never made up).
Paper: the most up-voted Hugging Face Daily Paper not picked before, explained in three lines.
"""
from __future__ import annotations

import re
from datetime import timedelta

from . import issues, state
from .scoring import ask
from .sources import Item, page_text

TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "i": {"type": "integer"},
        "name": {"type": "string"},
        "what": {"type": "string"},
        "try_it": {"type": "string"},
        "link": {"type": "string"},
        "why": {"type": "string"},
    },
    "required": ["i", "name", "what", "try_it", "link", "why"],
    "additionalProperties": False,
}
TOOL_SYSTEM = """You pick the Tool of the Day for an AI engineer. From the numbered candidates, choose ONE new
tool, library, framework, CLI, open model or API that can be tried in about 10 minutes. Prefer open source and
things that run locally or with a free tier; skip pure announcements, security advisories and policy news.
Return:
- i: the candidate number.
- name: the tool's name (max 5 words).
- what: what it is and what is new, max 25 words, plain language.
- try_it: ONE concrete first step copied from the material: an install or run command (pip install ...,
  npm i ..., ollama run ..., docker run ...) or, if the material gives none, a short instruction such as
  "Open the playground at <link>". Never invent package names, flags or URLs.
- link: the best URL to start from, taken from the material (repo, docs or the story URL).
- why: why an engineer would try it today, max 20 words."""

PAPER_SCHEMA = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {"type": "string"}}},
    "required": ["lines"],
    "additionalProperties": False,
}
PAPER_SYSTEM = """Explain one research paper to an AI engineer in exactly three short lines, from its abstract only:
1. What problem it tackles and the idea (max 22 words).
2. The headline result, with the number if the abstract gives one (max 22 words).
3. Why it matters in practice or who should read it (max 22 words).
Plain language, no hype, no invented numbers. Never mention the abstract, the material or anything missing or
truncated: if no number is given, state the main finding instead."""


def _today() -> int:
    return issues.issue_no(state.now().isoformat())


def pick_tool(st: dict, cfg: dict) -> dict | None:
    cutoff = (state.now() - timedelta(hours=72)).isoformat()
    done = set(st.setdefault("picks", {}).get("tools_done", []))
    cands = [e for e in st["archive"] if (e.get("found") or "") >= cutoff and e.get("id") not in done
             and e.get("category") in ("Tools & Releases", "AI/LLM", "Machine Learning", "Deep Learning", "Data Science", "Cloud")]
    cands = sorted(cands, key=lambda e: (e.get("category") != "Tools & Releases", -e.get("score", 0)))[:8]
    if not cands:
        return None
    blocks = [f"[{n}] {e['title']}\nURL: {e['url']}\nSummary: {e.get('summary') or ''}\n"
              f"Article text: {page_text(e['url'], 1500) or '(not available)'}" for n, e in enumerate(cands)]
    out = ask(TOOL_SYSTEM, "Candidates:\n\n" + "\n\n".join(blocks), TOOL_SCHEMA, cfg)
    e = cands[out["i"]] if 0 <= out.get("i", -1) < len(cands) else cands[0]
    st["picks"].setdefault("tools_done", []).append(e["id"])
    st["picks"]["tools_done"] = st["picks"]["tools_done"][-200:]
    return {"id": e["id"], "name": out["name"].strip(), "what": out["what"].strip(), "try_it": out["try_it"].strip(),
            "link": out["link"].strip() or e["url"], "why": out["why"].strip(), "source": e.get("source", ""),
            "story_url": e["url"]}


def pick_paper(papers: list[Item], st: dict, cfg: dict) -> dict | None:
    done = set(st.setdefault("picks", {}).get("papers_done", []))
    cands = sorted([p for p in papers if p.extra.get("paper_id") and p.extra["paper_id"] not in done],
                   key=lambda p: -(p.extra.get("upvotes") or 0))
    if not cands:
        return None
    p = cands[0]
    out = ask(PAPER_SYSTEM, f"Title: {p.title}\nAbstract: {p.summary}", PAPER_SCHEMA, cfg)
    st["picks"].setdefault("papers_done", []).append(p.extra["paper_id"])
    st["picks"]["papers_done"] = st["picks"]["papers_done"][-200:]
    pid = p.extra["paper_id"]
    return {"title": p.title, "lines": [l.strip() for l in out["lines"] if l.strip()][:3],
            "paper": f"https://arxiv.org/abs/{pid}", "hf": f"https://huggingface.co/papers/{pid}",
            "code": p.extra.get("code") or "", "project": p.extra.get("project") or "", "upvotes": p.extra.get("upvotes")}


TLDR_SCHEMA = {
    "type": "object",
    "properties": {"bullets": {"type": "array", "items": {
        "type": "object", "properties": {"text": {"type": "string"}, "story": {"type": "integer"}},
        "required": ["text", "story"], "additionalProperties": False}}},
    "required": ["bullets"],
    "additionalProperties": False,
}
TLDR_SYSTEM = """Write "In 30 seconds" for today's tech newsletter: exactly three bullets, one line each, max 18 words,
covering the three most useful stories for an AI engineer from the numbered list (prefer AI, ML, tools and cloud
over security). Plain language, concrete facts from the material, no hype, no emojis, no story numbers in the text.
story: the number of the story the bullet is about."""


def make_tldr(st: dict, cfg: dict, today: int) -> tuple[str, list[str]] | None:
    """Three one-line bullets for the day's top stories; rebuilt only when the top stories change."""
    day = [e for e in st["archive"] if e.get("found") and issues.issue_no(e["found"]) == today
           and e.get("category") != "Leaders & Strategy" and not e.get("article")]
    top = sorted(day, key=lambda e: -e.get("score", 0))[:8]
    if len(top) < 3:
        return None
    key = ",".join(sorted(e["id"] for e in top))
    if st["picks"].get("tldr_key") == key:
        return None
    lines = "\n".join(f"[{n}] ({e.get('category')}) {e['title']} - {e.get('why_it_matters', '')}" for n, e in enumerate(top))
    out = ask(TLDR_SYSTEM, "Stories:\n" + lines, TLDR_SCHEMA, cfg)
    bullets = [{"text": b["text"].strip().lstrip("-• ").strip(),
                "id": top[b["story"]]["id"] if 0 <= b.get("story", -1) < len(top) else ""}
               for b in out["bullets"] if b.get("text", "").strip()][:3]
    return (key, bullets) if bullets else None


def _meta(pick: dict) -> bool:
    """A pick that talks about its own source text ("the abstract is truncated") is redone."""
    text = " ".join(pick.get("lines") or [pick.get("what", ""), pick.get("why", "")])
    return bool(re.search(r"\b(abstract|truncated|the material|not (given|provided))\b", text, re.I))


def update(fetched: list[Item], st: dict, cfg: dict) -> None:
    """Refresh today's picks once per IST day (and retry a pick that failed or found nothing)."""
    picks = st.setdefault("picks", {})
    today = _today()
    if picks.get("issue") != today:
        picks.update({"issue": today, "tool": None, "paper": None, "tldr": [], "tldr_key": ""})
    papers = [i for i in fetched if i.extra.get("paper_id")]
    for key, fn in (("tool", lambda: pick_tool(st, cfg)), ("paper", lambda: pick_paper(papers, st, cfg))):
        if picks.get(key) and not _meta(picks[key]):
            continue
        try:
            picks[key] = fn()
            if picks[key]:
                print(f"{key} of the day: {picks[key].get('name') or picks[key].get('title')}")
        except Exception as exc:   # a failed pick never stops the run
            print(f"{key} of the day skipped: {exc}")
    try:
        got = make_tldr(st, cfg, today)
        if got:
            picks["tldr_key"], picks["tldr"] = got
            print("in 30 seconds:", " | ".join(b["text"] for b in picks["tldr"]))
    except Exception as exc:
        print(f"in 30 seconds skipped: {exc}")
    hist = picks.setdefault("history", {})
    hist[str(today)] = {k: picks.get(k) for k in ("tool", "paper", "tldr")}
    for k in sorted(hist, key=int)[:-60]:
        del hist[k]
