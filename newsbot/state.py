"""Small JSON state committed back to the repo: what we've seen and what's queued."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "state.json"
KEEP_DAYS = 21


def now() -> datetime:
    return datetime.now(timezone.utc)


def load() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"seen": {}, "titles": {}, "digest_queue": [], "archive": [], "arxiv_scored": {}, "bootstrapped": False}


def save(st: dict) -> None:
    cutoff = (now() - timedelta(days=KEEP_DAYS)).isoformat()
    st["seen"] = {k: v for k, v in st["seen"].items() if v >= cutoff}
    st["titles"] = {k: v for k, v in st["titles"].items() if v >= cutoff}
    st["arxiv_scored"] = {k: v for k, v in st.get("arxiv_scored", {}).items() if k >= cutoff[:10]}
    st["stories"] = [x for x in st.get("stories", []) if x["ts"] >= (now() - timedelta(days=7)).isoformat()]
    st["archive"] = st["archive"][-1500:]
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1, sort_keys=True))
