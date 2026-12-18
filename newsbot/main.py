"""Entry point.

  python -m newsbot.main alert     # every few minutes: fast sources, instant email for big news
  python -m newsbot.main digest    # once a day: papers/journals + everything queued, one email
Flags: --dry-run (print instead of email, don't save state)
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta

import yaml

from . import mailer, render, state
from .dedupe import fingerprint, same_story
from . import issues
from .compose import compose
from .enrich import enrich
from . import picks as picks_mod
from . import podcast
from .scoring import backend, keyword_prefilter, score_items
from .sources import Item, fetch_all

ROOT = state.ROOT


def load_cfg() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text())


def dedupe(items: list[Item], st: dict) -> list[Item]:
    """Drop items already seen, including the same story from a different outlet."""
    if not st.get("stories"):  # older state: seed from what's already in the feed
        st["stories"] = [{"ts": e.get("found", state.now().isoformat()), "fp": fingerprint(e["title"], e.get("summary", ""))}
                         for e in st.get("archive", [])]
    known = [s["fp"] for s in st["stories"]]
    fresh, keys, batch = [], set(), []
    for it in items:
        if it.id in st["seen"] or (it.title_key and it.title_key in st["titles"]) or it.title_key in keys:
            continue
        fp = fingerprint(it.title, it.summary)
        if any(same_story(fp, k) for k in known) or any(same_story(fp, k) for k in batch):
            mark_seen([it], st)
            continue
        keys.add(it.title_key)
        batch.append(fp)
        fresh.append(it)
    return fresh


def mark_seen(items: list[Item], st: dict) -> None:
    ts = state.now().isoformat()
    stories = st.setdefault("stories", [])
    for it in items:
        if it.id in st["seen"]:
            continue
        st["seen"][it.id] = ts
        if it.title_key:
            st["titles"][it.title_key] = ts
        stories.append({"ts": ts, "fp": fingerprint(it.title, it.summary)})


def unique_stories(entries: list[dict]) -> list[dict]:
    """Collapse duplicates in already-stored items, keeping the highest-scored copy."""
    kept: list[dict] = []
    fps: list[dict] = []
    for e in sorted(entries, key=lambda x: (-x.get("score", 0), x.get("found", ""))):
        fp = fingerprint(e.get("title", ""), e.get("summary", ""))
        if any(same_story(fp, k) for k in fps):
            continue
        fps.append(fp)
        kept.append(e)
    return sorted(kept, key=lambda x: x.get("found", ""))


def recent_first(items: list[Item]) -> list[Item]:
    return sorted(items, key=lambda i: i.published or "", reverse=True)


def merge(items: list[Item], scores: dict) -> list[dict]:
    ts = state.now().isoformat()
    out = []
    for it in items:
        if it.id not in scores:
            continue
        d = {**it.to_dict(), **scores[it.id], "found": ts}
        if it.extra.get("category"):  # the source decides the section (e.g. Leaders & Strategy)
            d["category"] = it.extra["category"]
        out.append(d)
    return out


def deliver(subject: str, html_body: str, text_body: str, dry: bool) -> None:
    if dry or not os.environ.get("SMTP_USER"):
        print(f"\n===== EMAIL (not sent{' - dry run' if dry else ' - SMTP not configured'}) =====\n"
              f"Subject: {subject}\n\n{text_body}")
        return
    mailer.send(subject, html_body, text_body)
    print(f"sent: {subject}")


SITE_FIELDS = ("id", "title", "url", "source", "category", "score", "why_it_matters", "found", "published", "extra", "summary", "article",
               "details", "points")


def drop_untrusted(entries: list[dict], cfg: dict) -> list[dict]:
    """Remove stored Hacker News items that link outside the trusted publisher list."""
    from .sources import trusted
    allow = {s["name"]: s.get("trusted_domains") for s in cfg["sources"] if s.get("trusted_domains")}
    return [e for e in entries if e.get("source") not in allow or trusted(e.get("url", ""), allow[e["source"]])]


def backfill_descriptions(st: dict, limit: int = 10) -> None:
    """Stories with no description from their feed: read it from the publisher's own page (tried once each)."""
    from .sources import page_description
    todo = [i for i in st["archive"] if len(i.get("summary") or "") < 60 and not i.get("desc_tried")
            and "news.google.com" not in (i.get("url") or "")]  # Google News links only redirect
    for it in sorted(todo, key=lambda i: i.get("found") or "", reverse=True)[:limit]:  # newest first
        it["desc_tried"] = True
        desc = page_description(it.get("url") or "")
        if desc:
            it["summary"] = desc


def write_site(st: dict, errors: list[str], cfg: dict | None = None) -> None:
    """Data files read by the web app in docs/ (served by GitHub Pages)."""
    site = ROOT / "docs"
    site.mkdir(exist_ok=True)
    backfill_descriptions(st)
    st["archive"] = unique_stories(drop_untrusted(st["archive"], cfg) if cfg else st["archive"])
    if cfg:
        enrich(st["archive"], cfg, cfg["scoring"].get("enrich_per_run", 25))  # popup details
        picks_mod.update(st.pop("_fetched", []), st, cfg)                      # Tool / Paper of the Day
        podcast.update(st, cfg)                                                # two-host audio episode
    st.pop("_fetched", None)
    (site / "picks.json").write_text(json.dumps({k: v for k, v in st.get("picks", {}).items() if k in ("issue", "tool", "paper", "tldr", "history")},
                                                separators=(",", ":")))
    items = [{k: (i.get(k) or "")[:320] if k == "summary" else i.get(k) for k in SITE_FIELDS} for i in st["archive"]]
    (site / "items.json").write_text(json.dumps(items, separators=(",", ":")))
    (site / "status.json").write_text(json.dumps({
        "last_run": state.now().isoformat(),
        "backend": backend(),
        "feed_errors": errors,
        "repo": os.environ.get("GITHUB_REPOSITORY", ""),
    }, indent=1))
    issues.build(site)  # back-issue pages: docs/issue01/, docs/issue02/ ...


def run_columns(cfg: dict, st: dict, fresh: list) -> list:
    """Write a short article for each new item from a column source (videos, IGN); return the rest."""
    cols = {s["name"]: s for s in cfg["sources"] if s.get("column")}
    videos = [i for i in fresh if i.source in cols]
    if not videos:
        return fresh
    rest = [i for i in fresh if i.source not in cols]
    cutoff = (state.now() - timedelta(hours=36)).isoformat()
    for name, src in cols.items():
        mine = sorted([v for v in videos if v.source == name], key=lambda v: v.published, reverse=True)
        recent = [v for v in mine if v.published >= cutoff][: src.get("max_per_run", 3)]
        mark_seen([v for v in mine if v not in recent], st)  # older videos: skip, don't pile up
        ts = state.now().isoformat()
        for v in recent:
            story = compose(v, cfg, src.get("category", name))
            if story:
                story["found"] = ts
                st["archive"].append(story)
                mark_seen([v], st)
                print(f"column article: {story['title']}")
    return rest


def run_alert(cfg: dict, st: dict, dry: bool) -> list[str]:
    items, errors = fetch_all(cfg["sources"], {"fast"})
    print(f"fetched {len(items)} items, {len(errors)} feed errors")
    for e in errors:
        print("  feed error:", e)
    fresh = recent_first(dedupe(items, st))
    st["_fetched"] = items   # for today's picks (not saved)

    bootstrap = not st.get("bootstrapped")
    if bootstrap:
        # First run: don't blast weeks of backlog. Only consider the last 24h, no instant alerts.
        cutoff = (state.now() - timedelta(hours=24)).isoformat()
        backlog = [i for i in fresh if i.published < cutoff]
        mark_seen(backlog, st)
        fresh = [i for i in fresh if i.published >= cutoff]
    else:
        # Newly added sources also have a backlog: skip anything older than max_age_hours.
        cutoff = (state.now() - timedelta(hours=cfg["scoring"].get("max_age_hours", 72))).isoformat()
        stale = [i for i in fresh if i.published and i.published < cutoff]
        mark_seen(stale, st)
        fresh = [i for i in fresh if not (i.published and i.published < cutoff)]

    fresh = run_columns(cfg, st, fresh)  # video columns (IGR India) are written up, not scored

    cap = cfg["scoring"]["max_items_per_run"]
    to_score, overflow = fresh[:cap], fresh[cap:]
    mark_seen(overflow, st)  # too old relative to the rest; drop instead of piling up
    print(f"{len(to_score)} new items to score")
    scored = merge(to_score, score_items(to_score, cfg))
    mark_seen(to_score, st)
    for s_ in scored:
        if s_.get("category") == "Leaders & Strategy":
            print(f"  leader {s_['score']}/10{' hype' if s_.get('hype') else ''}: {s_['title'][:90]}")

    alert_t, digest_t = cfg["scoring"]["alert_threshold"], cfg["scoring"]["digest_threshold"]
    alerts = [] if bootstrap else sorted([s for s in scored if s["score"] >= alert_t], key=lambda s: -s["score"])
    keep = [s for s in scored if s["score"] >= digest_t]
    # Security stays small (the reader's rule): per run keep every 8+ security story but at most
    # `security_per_run` (default 2) of the rest, best first.
    sec = sorted([s for s in keep if "Secur" in s.get("category", "") and s["score"] < alert_t], key=lambda s: -s["score"])
    drop = {id(s) for s in sec[cfg["scoring"].get("security_per_run", 2):]}
    keep = [s for s in keep if id(s) not in drop]
    # The Leaders' desk is its own section: any non-hype leader statement on AI, cloud or security (3+)
    leaders_t = cfg["scoring"].get("leaders_threshold", 3)
    keep += [s for s in scored if s.get("category") == "Leaders & Strategy" and not s.get("hype")
             and leaders_t <= s["score"] < digest_t]
    for s in keep:
        s["alerted"] = s in alerts
    st["digest_queue"].extend(keep)
    st["archive"].extend(keep)
    st["bootstrapped"] = True

    if alerts:
        html_body, text_body = render.alert_email(alerts)
        lead = alerts[0]["title"]
        subject = f'{cfg["email"]["subject_prefix"]} {lead[:90]}' + (f" (+{len(alerts)-1} more)" if len(alerts) > 1 else "")
        deliver(subject, html_body, text_body, dry)
    print(f"alerts: {len(alerts)}, queued for digest: {len(keep)}")
    return errors


def run_digest(cfg: dict, st: dict, dry: bool) -> list[str]:
    items, errors = fetch_all(cfg["sources"], {"daily"})
    print(f"fetched {len(items)} daily-tier items, {len(errors)} feed errors")
    for e in errors:
        print("  feed error:", e)
    fresh = dedupe(items, st)
    filtered_names = {s["name"] for s in cfg["sources"] if s.get("keyword_filter")}
    plain = [i for i in fresh if i.source not in filtered_names]
    papers = keyword_prefilter([i for i in fresh if i.source in filtered_names], cfg)

    today = state.now().date().isoformat()
    used = st.setdefault("arxiv_scored", {}).get(today, 0)
    room = max(0, cfg["scoring"]["arxiv_daily_cap"] - used)
    papers = papers[:room]
    st["arxiv_scored"][today] = used + len(papers)

    to_score = plain + papers
    print(f"{len(to_score)} papers/journal items to score ({len(fresh) - len(to_score)} filtered out)")
    scored = merge(to_score, score_items(to_score, cfg))
    mark_seen(fresh, st)
    keep = [s for s in scored if s["score"] >= cfg["scoring"]["digest_threshold"]]
    st["archive"].extend(keep)

    queue = unique_stories(st["digest_queue"] + keep)
    if queue:
        html_body, text_body = render.digest_email(queue)
        deliver(f'{cfg["email"]["digest_subject"]} ({len(queue)} items)', html_body, text_body, dry)
    else:
        print("nothing for the digest today")
    st["digest_queue"] = []
    return errors


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["alert", "digest"])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    cfg, st = load_cfg(), state.load()
    errors = (run_alert if args.mode == "alert" else run_digest)(cfg, st, args.dry_run)
    if not args.dry_run:
        write_site(st, errors, cfg)   # also fills popup details on stored stories
        state.save(st)


if __name__ == "__main__":
    main()
