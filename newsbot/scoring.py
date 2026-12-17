"""Rank items against the reader's profile with Claude, filtering hype."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile

import anthropic

from .sources import Item

SYSTEM = """You are a strict technical news editor for one reader. Score each item for how much it
deserves the reader's attention TODAY, given their profile. Be harsh: most items should score
below 6. Reserve 8-10 for things an engineer would regret missing for a day: a major model or
framework release, a breaking change or deprecation in widely used tools, an actively exploited
vulnerability in common AI/ML, Python, cloud or developer infrastructure, or a paper with a clear,
substantial advance. Follow the reader's priority order. Cyber security is important but must not crowd out the
rest: give security items 8+ only when a flaw is actively exploited or critical in widely used
developer, cloud, AI/ML or Python infrastructure; routine breaches, ransomware, scams and patch
round-ups score 5 or lower.
Use category "Cloud" for cloud platform news (AWS, Google Cloud, Azure, Kubernetes) and
"Leaders & Strategy" for announcements by tech leaders or company heads. A leader item scores
well only if it states something concrete (product direction, platform or API strategy,
model or open-source plans); interviews, personal views and corporate PR are hype.
Mark hype=true for drama, funding, lawsuits, personalities, predictions,
marketing with no technical content, or clickbait; hype items must score 3 or lower.
Write why_it_matters as one plain sentence aimed at a practising engineer (max 30 words).

Reader profile:
{profile}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "score": {"type": "integer"},
                    "category": {"type": "string", "enum": [
                        "AI/LLM", "Machine Learning", "Deep Learning", "Data Science",
                        "Cyber Security", "AI Security", "Tools & Releases", "Cloud", "Leaders & Strategy",
                        "Research", "Other"]},
                    "hype": {"type": "boolean"},
                    "why_it_matters": {"type": "string"},
                },
                "required": ["i", "score", "category", "hype", "why_it_matters"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}

BATCH = 20


def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic()  # reads ANTHROPIC_API_KEY


def backend() -> str:
    """Which scorer to use: an API key wins, then a Claude subscription token, then keywords."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "api"
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") and shutil.which("claude"):
        return "claude-subscription"
    return "keywords"


def _listing(chunk: list[Item]) -> str:
    return "\n\n".join(
        f"[{n}] source: {it.source}\ntitle: {it.title}\nsummary: {it.summary[:500]}"
        + (f"\nsignal: {json.dumps(it.extra)}" if it.extra else "")
        for n, it in enumerate(chunk)
    )


def _apply(results: list[dict], chunk: list[Item], out: dict) -> None:
    for r in results:
        i = r.get("i", -1)
        if 0 <= i < len(chunk):
            score = min(r["score"], 3) if r["hype"] else r["score"]
            out[chunk[i].id] = {"score": max(0, min(10, int(score))), "category": r["category"],
                                "hype": bool(r["hype"]), "why_it_matters": r["why_it_matters"]}


def score_items(items: list[Item], cfg: dict) -> dict[str, dict]:
    """Return {item_id: {score, category, hype, why_it_matters}}."""
    if not items:
        return {}
    mode = backend()
    print(f"scoring {len(items)} items with: {mode}")
    if mode == "keywords":
        return {it.id: keyword_score(it, cfg) for it in items}
    if mode == "claude-subscription":
        return _score_with_claude_code(items, cfg)

    client = _client()
    model = cfg["scoring"].get("model", "claude-opus-5-5")
    system = SYSTEM.format(profile=cfg["profile"].strip())
    out: dict[str, dict] = {}
    for start in range(0, len(items), BATCH):
        chunk = items[start:start + BATCH]
        listing = _listing(chunk)
        # Server-side refusal fallback is on for Opus/Sonnet/Fable; Haiku has none.
        fallback = {} if "haiku" in model else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        try:
            resp = client.beta.messages.create(
                model=model,
                max_tokens=8000,
                system=system,
                **fallback,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": f"Score these {len(chunk)} items:\n\n{listing}"}],
            )
            if resp.stop_reason == "refusal":
                raise RuntimeError("model declined this batch")
            text = next(b.text for b in resp.content if b.type == "text")
            _apply(json.loads(text)["results"], chunk, out)
        except (anthropic.APIStatusError, anthropic.APIConnectionError, RuntimeError, StopIteration,
                json.JSONDecodeError, KeyError) as exc:
            print(f"scoring batch failed ({type(exc).__name__}: {exc}); using keyword fallback")
            for it in chunk:
                out.setdefault(it.id, keyword_score(it, cfg))
    for it in items:  # anything the model skipped
        out.setdefault(it.id, keyword_score(it, cfg))
    return out


def _score_with_claude_code(items: list[Item], cfg: dict) -> dict[str, dict]:
    """Score through the Claude Code CLI, signed in with a Claude subscription.

    Uses CLAUDE_CODE_OAUTH_TOKEN (made with `claude setup-token`), so usage counts
    against your Pro/Max plan instead of API billing. Tools are switched off; the CLI
    only reads the prompt and returns JSON that matches SCHEMA.
    """
    model = cfg["scoring"].get("subscription_model", "sonnet")
    system = SYSTEM.format(profile=cfg["profile"].strip()) + \
        "\nReturn one result per item, using the item's [number] as i."
    out: dict[str, dict] = {}
    workdir = tempfile.mkdtemp(prefix="newsbot-")  # empty dir: no CLAUDE.md or settings to pick up
    for start in range(0, len(items), BATCH):
        chunk = items[start:start + BATCH]
        cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
               "--system-prompt", system, "--model", model, "--tools", "",
               "--strict-mcp-config", "--no-session-persistence", "--max-turns", "3"]
        try:
            proc = subprocess.run(cmd, input=f"Score these {len(chunk)} items:\n\n{_listing(chunk)}",
                                  capture_output=True, text=True, timeout=300, cwd=workdir)
            data = json.loads(proc.stdout)
            if data.get("is_error") or "structured_output" not in data:
                raise RuntimeError(str(data.get("result") or proc.stderr)[:300])
            _apply(data["structured_output"]["results"], chunk, out)
        except (subprocess.SubprocessError, json.JSONDecodeError, RuntimeError, KeyError, TypeError) as exc:
            print(f"claude CLI batch failed ({type(exc).__name__}: {exc}); using keyword fallback")
            for it in chunk:
                out.setdefault(it.id, keyword_score(it, cfg))
    for it in items:
        out.setdefault(it.id, keyword_score(it, cfg))
    return out


STRONG = ["release", "released", "launch", "introduc", "open-source", "open source", "cve-",
          "actively exploited", "zero-day", "0-day", "critical", "deprecat", "breaking"]
HYPE = ["funding", "raises", "valuation", "lawsuit", "sues", "drama", "fired", "rumor", "opinion"]


def keyword_score(it: Item, cfg: dict) -> dict:
    """Crude fallback used only when no API key is set or the API fails."""
    text = f"{it.title} {it.summary}".lower()
    hits = sum(t in text for t in cfg.get("topics", []))
    strong = sum(s in text for s in STRONG)
    hype = any(h in text for h in HYPE)
    score = min(7, 2 + hits + 2 * strong)  # never alerts on keywords alone
    if it.source == "CISA KEV":
        score = 7
    if hype:
        score = min(score, 3)
    return {"score": score, "category": "Other", "hype": hype,
            "why_it_matters": "(keyword match - AI scoring unavailable)"}


def keyword_prefilter(items: list[Item], cfg: dict) -> list[Item]:
    topics = [t.lower() for t in cfg.get("topics", [])]
    return [it for it in items if any(t in f"{it.title} {it.summary}".lower() for t in topics)]
