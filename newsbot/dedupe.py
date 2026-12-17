"""Spot the same story reported by different outlets.

Two items are the same story when they mention the same CVE, or when their headlines
(or headline + summary) share most of their distinctive words.
"""
from __future__ import annotations

import re

CVE = re.compile(r"CVE-\d{4}-\d{4,7}", re.I)

STOP = set("""
a an the and or but of to in on for with from by at as is are was were be been it its this that these
those into over under after before than then new now how why what when who will can could may might
about via your you our we they their his her has have had not no yes all any more most just also
hackers hacker attackers attacker exploit exploits exploited exploiting flaw flaws bug bugs vulnerability
vulnerabilities critical severe severity warns warn warning patch patched patches update updates
attack attacks actively security researchers report reports says said lets let users user using use
released release announces announced introducing introduces launch launches
cisa cybersecurity infrastructure agency u.s government ransomware gang gangs threat actor actors
""".split())


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w


def tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9][a-z0-9.\-]*[a-z0-9]|[a-z0-9]", text.lower())
    return {_stem(w) for w in words if len(w) > 2 and w not in STOP}


def fingerprint(title: str, summary: str = "") -> dict:
    return {
        "cves": sorted({c.upper() for c in CVE.findall(f"{title} {summary}")}),
        "title": sorted(tokens(title)),
        "full": sorted(tokens(f"{title} {summary[:300]}")),
    }


def _overlap(a: set, b: set) -> tuple[int, float]:
    if not a or not b:
        return 0, 0.0
    n = len(a & b)
    return n, n / min(len(a), len(b))


def same_story(f1: dict, f2: dict) -> bool:
    if set(f1["cves"]) & set(f2["cves"]):
        return True
    tn, tr = _overlap(set(f1["title"]), set(f2["title"]))
    if tn >= 3 and tr >= 0.6:
        return True
    fn, fr = _overlap(set(f1["full"]), set(f2["full"]))
    if fn >= 6 and fr >= 0.5:
        return True
    # Same product/name in both headlines and several shared details in the summaries.
    return tn >= 2 and fn >= 4 and fr >= 0.2
