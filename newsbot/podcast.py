"""The Daily Gradient podcast: a short two-host show for each issue.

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

SYSTEM = """You write "The Daily Gradient", a 5 to 6 minute daily tech podcast for AI engineers, with two hosts:
Mira (speaker A, leads the show) and Dev (speaker B, the hands-on engineer who adds the practical angle).
Write it like a good news podcast, not a list read aloud:
- Open with a warm one-line welcome, the issue number and date, and a one-sentence preview of the top stories.
- Cover the numbered stories in the order given, giving the first ones the most time. For each: what happened in
  plain words, the context a listener needs (what the company or tool is, what came before), and why it matters
  to an engineer, then a natural hand-off to the next story. The hosts react to each other briefly and naturally;
  no fake banter, no hype, no jokes about the news.
- If there is a Tool of the Day or a paper, give each a short segment near the end.
- Close with one line and "Signal over noise."
- About 750 to 900 words in total; each segment is one to three sentences spoken by one host.
- Write for the ear: no markdown, URLs, emojis, brackets or lists. Say acronyms the way people say them
  (e.g. "V L L M", "C V E", "G P U", "A W S"), say version numbers naturally ("version four point one"), and keep
  numbers that matter. Only use facts from the material; never invent numbers, quotes or dates.
- story: the number of the story a segment is about, or -1 for the intro, picks and the close."""


def _top(st: dict, today: int) -> list[dict]:
    day = [e for e in st["archive"] if e.get("found") and issues.issue_no(e["found"]) == today
           and e.get("category") != "Leaders & Strategy" and not e.get("article")]
    sec = [e for e in day if "secur" in (e.get("category") or "").lower()]
    rest = [e for e in day if e not in sec]
    ranked = sorted(rest, key=lambda e: -e.get("score", 0))[:6]
    # at most one security story, and never the lead (MJ's rule): it goes third
    return ranked[:2] + sorted(sec, key=lambda e: -e.get("score", 0))[:1] + ranked[2:]


def write_script(st: dict, cfg: dict, today: int, past: bool = False) -> dict | None:
    """A new script when the day's top stories change; None when nothing changed or too little news.
    past=True writes the episode for an earlier issue that never got one."""
    top = _top(st, today)
    if len(top) < 3:
        return None
    key = ",".join(sorted(e["id"] for e in top))
    pod = st.setdefault("podcast", {})
    if not past and pod.get("issue") == today and pod.get("key") == key:
        return None
    allp = st.get("picks", {})
    picks = allp if allp.get("issue") == today else (allp.get("history", {}).get(str(today)) or {})
    date = issues.FIRST_ISSUE + issues.timedelta(days=today - 1)
    parts = [f"Issue #{today:03d}, {date.strftime('%A %d %B %Y')}."]
    for n, e in enumerate(top):
        parts.append(f"[{n}] {e['title']} ({e.get('category')}, via {e.get('source')})\n"
                     f"Description: {e.get('summary') or ''}\nDetails: {e.get('details') or ''}\n"
                     f"Key points: {'; '.join(e.get('points') or [])}\nWhy it matters: {e.get('why_it_matters', '')}")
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
    if not past:
        pod.update({"issue": today, "key": key})
    return {"issue": today, "hosts": {k: v[0] for k, v in HOSTS.items()}, "segments": segs,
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


def update(st: dict, cfg: dict) -> None:
    """Write (and voice) today's episode when the top stories changed, and one missing episode of an
    earlier issue per run (so every issue gets one). Never stops the run."""
    today = issues.issue_no(issues.datetime.now(issues.timezone.utc).isoformat())
    _episode(st, cfg, today)
    if not _model():
        return
    for n in range(today - 1, 0, -1):
        f = AUDIO / f"{issues.slug(n)}.json"
        if not (f.exists() and json.loads(f.read_text()).get("audio")) and len(_top(st, n)) >= 3:
            print(f"podcast: recording the missing episode for issue {n}")
            _episode(st, cfg, n, past=True)
            break


def _episode(st: dict, cfg: dict, today: int, past: bool = False) -> None:
    try:
        ep = write_script(st, cfg, today, past)
    except Exception as exc:
        print(f"podcast script skipped: {exc}")
        return
    saved = AUDIO / f"{issues.slug(today)}.json"
    if not ep and not past and saved.exists() and _model():     # same script, but no audio made last time: voice it now
        old = json.loads(saved.read_text())
        if old.get("issue") == today and not old.get("audio"):
            ep = old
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
    (AUDIO / f"{issues.slug(today)}.json").write_text(json.dumps(ep, ensure_ascii=False, separators=(",", ":")))
    build_index()
    words = sum(len(s["text"].split()) for s in ep["segments"])
    print(f"podcast: {len(ep['segments'])} segments, {words} words" + (f", {ep.get('duration')} s audio" if mp3 else ""))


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
    """docs/audio/index.json: every episode that has audio, newest first, with its recording time and
    timestamped chapters. The workflow keeps exactly these MP3 files in the "audio" release."""
    eps = []
    for f in sorted(AUDIO.glob("issue*.json")):
        ep = json.loads(f.read_text())
        if ep.get("audio"):
            eps.append({"issue": ep["issue"], "audio": ep["audio"], "duration": ep.get("duration"),
                        "made": ep.get("made", ""), "hosts": ep.get("hosts", {}), "chapters": chapters(ep)})
    eps.sort(key=lambda e: -e["issue"])
    (AUDIO / "index.json").write_text(json.dumps(eps, ensure_ascii=False, separators=(",", ":")))
    return eps
