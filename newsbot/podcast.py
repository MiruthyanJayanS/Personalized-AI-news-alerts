"""The Daily Gradient podcast: one two-host show per issue that sums up the whole day.

Claude writes the script (two hosts who explain each story with context, not a list read out),
and Kokoro, an open-source neural text-to-speech model, voices it on the GitHub runner.
Outputs, per IST issue:
  docs/audio/issueNN.json  script, chapter times per story, and the audio file name (committed)
  docs/audio/issueNN-<hash>.mp3  the episode (uploaded to the "audio" GitHub release by the
                                 workflow, never committed, so the repository stays small)
Without the voice model (local runs, tests) only the script is written; the site then reads
that script aloud with the browser's own voice.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from . import issues
from .scoring import ask

AUDIO = issues.DOCS / "audio"
HOSTS = {"A": ("Mira", "af_heart"), "B": ("Dev", "am_michael")}   # Kokoro voices
GAP = {"same": 0.18, "turn": 0.42, "story": 0.85}                 # seconds of silence

SCHEMA = {
    "type": "object",
    "properties": {
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "speaker": {"type": "string", "enum": ["A", "B"]},
                    "text": {"type": "string"},
                    "story": {"type": "integer"},
                },
                "required": ["speaker", "text", "story"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["segments"],
    "additionalProperties": False,
}

SYSTEM = """You write "The Daily Gradient", the one daily tech podcast for AI engineers that sums up the whole day,
with two hosts: Mira (speaker A, leads the show) and Dev (speaker B, the hands-on engineer who adds the practical angle).
Every story of the day is in the material, numbered. Every one of them must be covered, so a listener misses nothing.
Write it like a good news podcast, not a list read aloud:
- Open with a warm one-line welcome, the issue number and date, and a one-sentence preview of the day's biggest stories.
- Part one, the big stories: the stories marked DEEP, in the order given. For each: what happened in plain words, the
  context a listener needs (what the company or tool is, what came before), and why it matters to an engineer, then a
  natural hand-off. The hosts react to each other briefly and naturally; no fake banter, no hype, no jokes about the news.
- Part two, "the rest of the day": every other story, grouped loosely by topic, one or two sentences each saying what
  happened and why it matters. Keep security news short and calm. Name the source when it adds trust.
- If there is a Tool of the Day or a paper, give each a short segment near the end.
- Close with one line and "Signal over noise."
- Each segment is one to three sentences spoken by one host and is about ONE story only; never merge two stories into
  one segment (listeners jump to a story by its segment). Length: about 150 words per deep story and 30 to 45 words
  per round-up story.
- Write for the ear: no markdown, URLs, emojis, brackets or lists. Say acronyms the way people say them
  (e.g. "V L L M", "C V E", "G P U", "A W S"), say version numbers naturally ("version four point one"), and keep
  numbers that matter. Only use facts from the material; never invent numbers, quotes or dates.
- story: the number of the story a segment is about, or -1 for the intro, picks and the close."""

DEEP = 6        # stories told in depth; every other story of the day gets a short round-up line
MAX_STORIES = 32


def _top(st: dict, n: int) -> tuple[list[dict], int]:
    """Every story of issue n, the big ones first: (stories, how many are told in depth).
    At most one security story is told in depth and it is never the lead (MJ's rule)."""
    day = [e for e in st["archive"] if e.get("found") and issues.issue_no(e["found"]) == n]
    score = lambda e: -e.get("score", 0)
    sec = sorted([e for e in day if "secur" in (e.get("category") or "").lower()], key=score)
    main = sorted([e for e in day if e not in sec and e.get("category") != "Leaders & Strategy"
                   and not e.get("article")], key=score)
    deep = main[:2] + sec[:1] + main[2:DEEP - 1] if main else []
    rest = [e for e in sorted(day, key=lambda e: (e.get("category") or "", score(e))) if e not in deep]
    return (deep + rest)[:MAX_STORIES], len(deep)


def write_script(st: dict, cfg: dict, n: int) -> dict | None:
    """The one episode of issue n, covering every story of that day; None when the day has too little news."""
    top, deep = _top(st, n)
    if len(top) < 3:
        return None
    allp = st.get("picks", {})
    picks = allp if allp.get("issue") == n else (allp.get("history", {}).get(str(n)) or {})
    date = issues.FIRST_ISSUE + issues.timedelta(days=n - 1)
    parts = [f"Issue #{n:03d}, {date.strftime('%A %d %B %Y')}. {len(top)} stories today."]
    for k, e in enumerate(top):
        if k < deep:
            parts.append(f"[{k}] DEEP. {e['title']} ({e.get('category')}, via {e.get('source')})\n"
                         f"Description: {e.get('summary') or ''}\nDetails: {e.get('details') or ''}\n"
                         f"Key points: {'; '.join(e.get('points') or [])}\nWhy it matters: {e.get('why_it_matters', '')}")
        else:
            parts.append(f"[{k}] ROUND-UP. {e['title']} ({e.get('category')}, via {e.get('source')})\n"
                         f"Description: {(e.get('summary') or '')[:400]}\nWhy it matters: {e.get('why_it_matters', '')}")
    if picks.get("tool"):
        t = picks["tool"]
        parts.append(f"Tool of the Day: {t['name']}. {t['what']} Why try it: {t['why']}")
    if picks.get("paper"):
        p = picks["paper"]
        parts.append(f"Paper of the day: {p['title']}. {' '.join(p.get('lines') or [])}")
    out = ask(SYSTEM, "\n\n".join(parts), SCHEMA, cfg)
    segs = [{"speaker": s["speaker"] if s["speaker"] in HOSTS else "A", "text": s["text"].strip(),
             "id": top[s["story"]]["id"] if 0 <= s.get("story", -1) < len(top) else ""}
            for s in out["segments"] if s.get("text", "").strip()]
    if len(segs) < 4:
        return None
    return {"issue": n, "final": True, "hosts": {k: v[0] for k, v in HOSTS.items()}, "segments": segs,
            "stories": [{"id": e["id"], "title": e["title"]} for e in top]}


def _model() -> tuple[str, str] | None:
    d = Path(os.environ.get("KOKORO_DIR", Path.home() / ".cache" / "kokoro"))
    m, v = d / "kokoro-v1.0.onnx", d / "voices-v1.0.bin"
    return (str(m), str(v)) if m.exists() and v.exists() else None


def synth(ep: dict) -> Path | None:
    """Voice the script into an MP3 and add chapter start times (seconds) to each segment."""
    files = _model()
    if not files:
        print("podcast: no voice model, script only")
        return None
    try:
        import numpy as np
        import soundfile as sf
        from kokoro_onnx import Kokoro
    except ImportError:
        print("podcast: kokoro-onnx not installed, script only")
        return None
    k = Kokoro(*files)
    chunks, t, sr, prev = [], 0.0, 24000, None
    for s in ep["segments"]:
        if prev is not None:
            gap = GAP["story"] if s["id"] != prev["id"] else GAP["turn"] if s["speaker"] != prev["speaker"] else GAP["same"]
            chunks.append(np.zeros(int(sr * gap), dtype=np.float32)); t += gap
        audio, sr = k.create(s["text"], voice=HOSTS[s["speaker"]][1], speed=1.0, lang="en-us")
        s["t"] = round(t, 2)
        chunks.append(audio.astype(np.float32)); t += len(audio) / sr
        prev = s
    ep["duration"] = round(t, 1)
    digest = hashlib.sha1(json.dumps(ep["segments"]).encode()).hexdigest()[:8]
    AUDIO.mkdir(parents=True, exist_ok=True)
    mp3 = AUDIO / f"{issues.slug(ep['issue'])}-{digest}.mp3"
    # libsndfile (bundled with soundfile) encodes MP3 itself: no ffmpeg needed on the runner; ~80 kbps mono
    sf.write(mp3, np.concatenate(chunks), sr, format="MP3", subtype="MPEG_LAYER_III",
             bitrate_mode="CONSTANT", compression_level=0.5)
    return mp3


RECORD_HOUR = 19      # IST: the day's one episode is recorded by the 8 PM run, after the last edition
KEEP_DAYS = 14        # episodes older than this are zipped for download and removed (newsbot/backup.py)


def _saved(n: int) -> dict:
    f = AUDIO / f"{issues.slug(n)}.json"
    return json.loads(f.read_text()) if f.exists() else {}


def update(st: dict, cfg: dict, now=None) -> None:
    """One episode per issue that sums up the whole day: recorded once, by the evening run (one script
    call a day). Also records the episode of one earlier issue (within the last two weeks) that never got
    a full-day episode, and voices a saved script whose audio failed last time. Never stops the run."""
    now = now or issues.datetime.now(issues.timezone.utc)
    today = issues.issue_no(now.isoformat())
    ist_hour = (now + issues.timedelta(hours=5, minutes=30)).hour
    if ist_hour >= RECORD_HOUR:
        _episode(st, cfg, today)
    if not _model():
        return
    for n in range(today - 1, max(0, today - KEEP_DAYS), -1):
        old = _saved(n)
        if old.get("archived"):
            break
        if not old.get("final") or not old.get("audio"):
            if old.get("final") or len(_top(st, n)[0]) >= 3:
                print(f"podcast: recording the full-day episode for issue {n}")
                _episode(st, cfg, n)
                break


def _episode(st: dict, cfg: dict, n: int) -> None:
    old = _saved(n)
    if old.get("archived") or (old.get("final") and old.get("audio")):
        return                                       # this issue already has its one episode
    ep = None
    if old.get("final") and _model():                # script written, but no audio made last time: voice it now
        ep = old
    else:
        try:
            ep = write_script(st, cfg, n)
        except Exception as exc:
            print(f"podcast script skipped: {exc}")
            return
    if not ep:
        return
    try:
        mp3 = synth(ep)
    except Exception as exc:
        print(f"podcast audio skipped: {exc}")
        mp3 = None
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if mp3 and repo:
        ep["audio"] = f"https://github.com/{repo}/releases/download/audio/{mp3.name}"
        ep["made"] = issues.datetime.now(issues.timezone.utc).isoformat(timespec="seconds")
    AUDIO.mkdir(parents=True, exist_ok=True)
    (AUDIO / f"{issues.slug(n)}.json").write_text(json.dumps(ep, ensure_ascii=False, separators=(",", ":")))
    build_index()
    words = sum(len(s["text"].split()) for s in ep["segments"])
    print(f"podcast: issue {n}, {len(ep['segments'])} segments, {words} words" + (f", {ep.get('duration')} s audio" if mp3 else ""))


def chapters(ep: dict) -> list[dict]:
    """Where each story starts in the episode: [{t, id, title}] (id "" for the intro and the sign-off)."""
    titles = {x["id"]: x["title"] for x in ep.get("stories", [])}
    out = []
    for k, sg in enumerate(ep.get("segments", [])):
        if k == 0 or sg.get("id") != ep["segments"][k - 1].get("id"):
            out.append({"t": sg.get("t", 0), "id": sg.get("id", ""),
                        "title": titles.get(sg.get("id"), "Intro" if k == 0 else "Tool, paper and sign-off")})
    return out


def build_index() -> list[dict]:
    """docs/audio/index.json: every episode (with audio, or archived to a downloaded zip), newest first, with its recording time and
    timestamped chapters. The workflow keeps exactly the listed MP3 files in the "audio" release."""
    eps = []
    for f in sorted(AUDIO.glob("issue*.json")):
        ep = json.loads(f.read_text())
        if ep.get("audio") or ep.get("archived"):
            eps.append({"issue": ep["issue"], "audio": ep.get("audio", ""), "duration": ep.get("duration"),
                        "made": ep.get("made", ""), "hosts": ep.get("hosts", {}), "chapters": chapters(ep),
                        **({"archived": ep["archived"]} if ep.get("archived") else {})})
    eps.sort(key=lambda e: -e["issue"])
    (AUDIO / "index.json").write_text(json.dumps(eps, ensure_ascii=False, separators=(",", ":")))
    return eps
