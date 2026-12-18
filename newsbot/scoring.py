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
"Leaders & Strategy" for what tech leaders and company heads say. A leader item scores 6-7
when a well-known tech leader says something substantive about AI, ML, deep learning, cloud or
cyber security: product or model direction, platform or API strategy, open-source plans, compute
and infrastructure bets, safety or security positions, or a clear view on where the field is going.
A leader's warning or forecast about AI risk, safety, jobs, compute or security is NOT hype when it
gives reasons or specifics. It is hype only if it is about personalities, feuds, politics, pay,
wealth, stock moves or empty slogans.
Use "India Special" for Indian inventions, research, space tech and defence tech: score 6-7 for a real
milestone (launch, successful test, induction, patent, peer-reviewed result, first-of-its-kind product),
8 for a landmark; announcements of intent, ministers' speeches and ceremonies score 4 or lower.
Use "Markets" for stock and economy news. Score it 6+ ONLY when it is a large move or trend tied to
technology (IT, semiconductors, AI, telecom, data centres, chip policy) that clearly affects the Indian
economy or Indian tech, or a global tech-market shift (Nasdaq, AI/chip stocks, major earnings) with
knock-on effects for India. Say that effect in why_it_matters. Routine daily closes, stock tips, target
prices and single small-cap moves score 3 or lower.
Mark hype=true for drama, funding, lawsuits, personalities, idle predictions,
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
                        "India Special", "Markets", "Research", "Other"]},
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


def _has_claude_login() -> bool:
    return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")) and bool(shutil.which("claude"))


def _has_chatgpt_login() -> bool:
    home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
    return os.path.isfile(os.path.join(home, "auth.json")) and bool(shutil.which("codex"))


def backends() -> list[str]:
    """Scorers available on this run, best first.

    SCORER (a repo variable) picks the login to try first: "claude" or "openai".
    The other login, if set up, is the backup when the first one fails (for example
    when its plan's usage limit is hit). An API key always wins; keywords are last.
    """
    if os.environ.get("ANTHROPIC_API_KEY"):
        return ["api"]
    logins = {"claude-subscription": _has_claude_login(), "chatgpt-subscription": _has_chatgpt_login()}
    order = ["chatgpt-subscription", "claude-subscription"] if os.environ.get("SCORER", "").lower() in ("openai", "chatgpt", "codex") \
        else ["claude-subscription", "chatgpt-subscription"]
    return [b for b in order if logins[b]] or ["keywords"]


def backend() -> str:
    """The scorer used first on this run (shown on the site)."""
    return backends()[0]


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
    chain = backends()
    mode = chain[0]
    print(f"scoring {len(items)} items with: {' -> '.join(chain)}")
    if mode == "keywords":
        return {it.id: keyword_score(it, cfg) for it in items}
    if mode != "api":
        return _score_with_logins(items, cfg, chain)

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


def _system(cfg: dict) -> str:
    return SYSTEM.format(profile=cfg["profile"].strip()) + \
        "\nReturn one result per item, using the item's [number] as i."


def ask_claude(system: str, prompt: str, schema: dict, cfg: dict, workdir: str) -> dict:
    """One structured answer from the Claude Code CLI, signed in with a Claude subscription.

    Uses CLAUDE_CODE_OAUTH_TOKEN (made with `claude setup-token`), so usage counts
    against your Pro/Max plan instead of API billing. Tools are switched off.
    """
    model = cfg["scoring"].get("subscription_model", "sonnet")
    cmd = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(schema),
           "--system-prompt", system, "--model", model, "--tools", "",
           "--strict-mcp-config", "--no-session-persistence", "--max-turns", "3"]
    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=300, cwd=workdir)
    data = json.loads(proc.stdout)
    if data.get("is_error") or "structured_output" not in data:
        raise RuntimeError(str(data.get("result") or proc.stderr)[:300])
    return data["structured_output"]


def ask_codex(system: str, prompt: str, schema: dict, cfg: dict, workdir: str) -> dict:
    """One structured answer from OpenAI's Codex CLI, signed in with a ChatGPT plan (auth.json in CODEX_HOME).

    Read-only sandbox, no git repo, nothing saved; the answer must match the schema.
    """
    schema_path = os.path.join(workdir, "schema.json")
    out_path = os.path.join(workdir, "out.json")
    with open(schema_path, "w") as f:
        json.dump(schema, f)
    if os.path.exists(out_path):
        os.remove(out_path)
    cmd = ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only",
           "--output-schema", schema_path, "-o", out_path]
    if cfg["scoring"].get("openai_model"):
        cmd += ["--model", cfg["scoring"]["openai_model"]]
    full = system + "\n\nDo not run any commands or read any files; just answer.\n\n" + prompt
    proc = subprocess.run(cmd + ["-"], input=full, capture_output=True, text=True, timeout=300, cwd=workdir)
    if proc.returncode != 0 or not os.path.exists(out_path):
        raise RuntimeError(f"codex exit {proc.returncode}: {proc.stderr[-300:]}")
    with open(out_path) as f:
        return json.load(f)


def ask_api(system: str, prompt: str, schema: dict, cfg: dict, workdir: str = "") -> dict:
    """One structured answer from the Claude API (ANTHROPIC_API_KEY)."""
    model = cfg["scoring"].get("model", "claude-opus-5-5")
    fallback = {} if "haiku" in model else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    resp = _client().beta.messages.create(
        model=model, max_tokens=8000, system=system, **fallback,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": prompt}])
    if resp.stop_reason == "refusal":
        raise RuntimeError("model declined")
    return json.loads(next(b.text for b in resp.content if b.type == "text"))


ASKERS = {"api": ask_api, "claude-subscription": ask_claude, "chatgpt-subscription": ask_codex}


def ask(system: str, prompt: str, schema: dict, cfg: dict) -> dict:
    """A structured answer from the first working backend (API key, Claude login, ChatGPT login)."""
    workdir = tempfile.mkdtemp(prefix="newsbot-")
    last: Exception | None = None
    for name in backends():
        if name not in ASKERS:
            continue
        try:
            return ASKERS[name](system, prompt, schema, cfg, workdir)
        except Exception as exc:  # try the next login
            print(f"{name} failed ({type(exc).__name__}: {str(exc)[:200]})")
            last = exc
    raise RuntimeError(f"no AI backend available ({last})")


def _claude_batch(chunk: list[Item], cfg: dict, workdir: str) -> list[dict]:
    return ask_claude(_system(cfg), f"Score these {len(chunk)} items:\n\n{_listing(chunk)}", SCHEMA, cfg, workdir)["results"]


def _codex_batch(chunk: list[Item], cfg: dict, workdir: str) -> list[dict]:
    return ask_codex(_system(cfg), f"Score these {len(chunk)} items:\n\n{_listing(chunk)}", SCHEMA, cfg, workdir)["results"]


LOGIN_SCORERS = {"claude-subscription": _claude_batch, "chatgpt-subscription": _codex_batch}


def _score_with_logins(items: list[Item], cfg: dict, chain: list[str]) -> dict[str, dict]:
    """Score with a plan login (Claude or ChatGPT). If one fails on a batch, try the next."""
    out: dict[str, dict] = {}
    workdir = tempfile.mkdtemp(prefix="newsbot-")  # empty dir: no project instructions to pick up
    fails: dict[str, int] = {}
    for start in range(0, len(items), BATCH):
        chunk = items[start:start + BATCH]
        for name in [b for b in chain if b in LOGIN_SCORERS and fails.get(b, 0) < 2]:
            try:
                _apply(LOGIN_SCORERS[name](chunk, cfg, workdir), chunk, out)
                break
            except (subprocess.SubprocessError, OSError, json.JSONDecodeError, RuntimeError, KeyError, TypeError) as exc:
                print(f"{name} batch failed ({type(exc).__name__}: {str(exc)[:200]}); trying the next scorer")
                fails[name] = fails.get(name, 0) + 1  # after 2 failures (limit hit, expired login) skip it
        else:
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
