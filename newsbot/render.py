"""HTML for emails and the archive page."""
from __future__ import annotations

import html
from collections import defaultdict
from datetime import datetime, timezone

STYLE = ("font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;"
         "max-width:680px;margin:0 auto;color:#1f2328;line-height:1.45")


def _e(s) -> str:
    return html.escape(str(s or ""))


def _card(it: dict) -> str:
    extra = it.get("extra") or {}
    disc = f' · <a href="{_e(extra["discussion"])}" style="color:#57606a">discussion</a>' if extra.get("discussion") else ""
    return (
        f'<div style="border-left:4px solid {"#cf222e" if it["score"] >= 8 else "#0969da"};'
        f'padding:8px 12px;margin:12px 0;background:#f6f8fa">'
        f'<div style="font-size:12px;color:#57606a">{_e(it["category"])} · {_e(it["source"])} · score {it["score"]}/10{disc}</div>'
        f'<div style="font-size:16px;font-weight:600;margin:4px 0"><a href="{_e(it["url"])}" style="color:#1f2328">{_e(it["title"])}</a></div>'
        f'<div style="font-size:14px">{_e(it["why_it_matters"])}</div></div>'
    )


def _text(it: dict) -> str:
    return f"[{it['score']}/10] {it['title']}\n  {it['why_it_matters']}\n  {it['url']}\n"


def alert_email(items: list[dict]) -> tuple[str, str]:
    body = "".join(_card(i) for i in items)
    html_out = f'<div style="{STYLE}"><h2 style="margin:0 0 4px">Needs your attention</h2>{body}' \
               f'<p style="font-size:12px;color:#57606a">Sent by your AI news filter.</p></div>'
    return html_out, "\n".join(_text(i) for i in items)


def digest_email(items: list[dict]) -> tuple[str, str]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for it in sorted(items, key=lambda x: -x["score"]):
        groups[it["category"]].append(it)
    parts, text = [], []
    for cat, its in sorted(groups.items(), key=lambda kv: -max(i["score"] for i in kv[1])):
        parts.append(f'<h3 style="margin:20px 0 4px">{_e(cat)} ({len(its)})</h3>' + "".join(_card(i) for i in its))
        text.append(f"== {cat} ==\n" + "\n".join(_text(i) for i in its))
    day = datetime.now(timezone.utc).strftime("%A %d %B %Y")
    html_out = f'<div style="{STYLE}"><h2 style="margin:0">Daily digest</h2>' \
               f'<div style="color:#57606a;font-size:13px">{day} · {len(items)} items</div>{"".join(parts)}</div>'
    return html_out, "\n".join(text)


def archive_page(items: list[dict]) -> str:
    rows = "".join(
        f'<div class="it" data-cat="{_e(i["category"])}">{_card(i)}<div class="when">{_e(i.get("found","")[:16].replace("T"," "))} UTC</div></div>'
        for i in sorted(items, key=lambda x: x.get("found", ""), reverse=True)[:400]
    )
    cats = sorted({i["category"] for i in items})
    buttons = "".join(f'<button onclick="f(\'{_e(c)}\')">{_e(c)}</button>' for c in cats)
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>AI News Alerts archive</title>
<style>body{{background:#fff;margin:24px}} .when{{font-size:11px;color:#8c959f;margin:-8px 0 0 16px}}
button{{margin:2px;padding:4px 10px;border:1px solid #d0d7de;border-radius:14px;background:#fff;cursor:pointer}}</style>
</head><body><div style="{STYLE}"><h1>AI News Alerts</h1>
<div><button onclick="f('')">All</button>{buttons}</div>{rows}</div>
<script>function f(c){{document.querySelectorAll('.it').forEach(e=>e.style.display=(!c||e.dataset.cat===c)?'':'none')}}</script>
</body></html>"""
