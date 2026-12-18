"""Fetch items from every configured source into one common shape."""
from __future__ import annotations

import hashlib
import json
import html
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone

import feedparser
import requests

UA = "ai-news-alerts/0.1 (+personal news filter)"
TIMEOUT = 20


@dataclass
class Item:
    source: str
    tier: str
    title: str
    url: str
    summary: str = ""
    published: str = ""          # ISO 8601 UTC
    extra: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        return hashlib.sha1(norm_url(self.url).encode()).hexdigest()[:16]

    @property
    def title_key(self) -> str:
        """Loose key used to merge the same story reported by several sources."""
        words = re.findall(r"[a-z0-9]+", self.title.lower())
        return " ".join(w for w in words if len(w) > 2)[:80]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["id"] = self.id
        return d


def norm_url(url: str) -> str:
    url = url.strip()
    url = re.sub(r"[?#].*$", "", url) if "arxiv.org" not in url else url
    url = re.sub(r"^http://", "https://", url)
    url = url.replace("arxiv.org/pdf/", "arxiv.org/abs/").rstrip("/")
    url = re.sub(r"v\d+$", "", url) if "arxiv.org/abs/" in url else url
    return url


def clean(text: str, limit: int = 600) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _iso(struct) -> str:
    if not struct:
        return ""
    return datetime.fromtimestamp(time.mktime(struct), tz=timezone.utc).isoformat()


def _get(url: str, tries: int = 3) -> requests.Response:
    """GET with a short retry: feeds like YouTube's often answer 5xx or time out for a moment."""
    import time
    for n in range(tries):
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=TIMEOUT)
            if r.status_code < 500 or n == tries - 1:
                r.raise_for_status()
                return r
        except (requests.ConnectionError, requests.Timeout):
            if n == tries - 1:
                raise
        time.sleep(2 + 4 * n)
    raise RuntimeError("unreachable")


def _fetch_page(url: str) -> str:
    """Raw HTML of an article page (first 600 KB), or "" on any problem."""
    if not url or "news.google.com" in url:
        return ""
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=8, stream=True)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return ""
        return r.raw.read(600_000, decode_content=True).decode(r.encoding or "utf-8", "ignore")
    except (requests.RequestException, OSError, ValueError):
        return ""


def page_text(url: str, limit: int = 4000) -> str:
    """The article's own paragraphs as plain text (for writing key points), or ""."""
    page = _fetch_page(url)
    paras = [clean(p, 2000) for p in _PARA.findall(page)]
    return " ".join(p for p in paras if len(p) > 60)[:limit]


_META = re.compile(
    r"""<meta[^>]+(?:property|name)=["'](?:og:description|twitter:description|description)["'][^>]*>""", re.I)
_CONTENT = re.compile(r"""content=["']([^"']+)["']""", re.I)
_JSONLD_DESC = re.compile(r'"description"\s*:\s*"((?:[^"\\]|\\.){40,600})"')
_PARA = re.compile(r"<p[^>]*>(.*?)</p>", re.I | re.S)


def page_description(url: str) -> str:
    """The publisher's own description of a page, read from the official site.

    Tries, in order: og/twitter/meta description, the JSON-LD description, then the
    first real paragraph of the article. Never invents text.
    """
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=8, stream=True)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return ""
        page = r.raw.read(600_000, decode_content=True).decode(r.encoding or "utf-8", "ignore")
    except (requests.RequestException, OSError, ValueError):
        return ""
    for tag in _META.findall(page):
        m = _CONTENT.search(tag)
        if m and len(m.group(1).strip()) > 40:
            return clean(m.group(1))
    m = _JSONLD_DESC.search(page)
    if m:
        return clean(m.group(1).encode().decode("unicode_escape", "ignore"))
    for p in _PARA.findall(page):
        text = clean(p)
        if len(text) > 80:
            return text
    return ""


def fetch_rss(src: dict) -> list[Item]:
    feed = feedparser.parse(_get(src["url"]).content)
    out = []
    for e in feed.entries[:100]:
        link = e.get("link") or ""
        if not link:
            continue
        title = clean(e.get("title", ""), 300)
        if "/releases.atom" in src["url"]:  # GitHub release titles are often just "v1.2.3"
            product = src["name"].replace(" releases", "")
            if product.lower() not in title.lower():
                title = f"{product} {title}"
        out.append(Item(
            source=src["name"], tier=src["tier"], title=title,
            url=link, summary=clean(e.get("summary", "")),
            published=_iso(e.get("published_parsed") or e.get("updated_parsed")),
        ))
    return out


def _domain(url: str) -> str:
    m = re.match(r"https?://([^/:]+)", url or "")
    return (m.group(1).lower() if m else "").removeprefix("www.")


def trusted(url: str, allow: list[str]) -> bool:
    d = _domain(url)
    return any(d == a or d.endswith("." + a) for a in allow)


def fetch_hn(src: dict) -> list[Item]:
    data = _get(src["url"]).json()
    min_points = src.get("min_points", 150)
    allow = src.get("trusted_domains") or []
    out = []
    for h in data.get("hits", []):
        if (h.get("points") or 0) < min_points:
            continue
        if allow and not trusted(h.get("url") or "", allow):
            continue  # Hacker News links anywhere; keep only stories from trusted publishers
        hn_link = f"https://news.ycombinator.com/item?id={h['objectID']}"
        summary = clean(h.get("story_text") or "")
        if not summary and h.get("url"):
            summary = page_description(h["url"])  # HN gives only a link; use the article's own blurb
        out.append(Item(
            source=src["name"], tier=src["tier"], title=h.get("title") or "",
            url=h.get("url") or hn_link, summary=summary,
            published=h.get("created_at", ""),
            extra={"points": h.get("points"), "comments": h.get("num_comments"), "discussion": hn_link},
        ))
    return out


def fetch_hf_papers(src: dict) -> list[Item]:
    data = _get(src["url"]).json()
    min_up = src.get("min_upvotes", 30)
    out = []
    for p in data:
        paper = p.get("paper", {})
        if (paper.get("upvotes") or 0) < min_up:
            continue
        pid = paper.get("id", "")
        out.append(Item(
            source=src["name"], tier=src["tier"], title=clean(paper.get("title", ""), 300),
            url=f"https://arxiv.org/abs/{pid}", summary=clean(paper.get("summary", ""), 2500),   # whole abstract for the Paper corner
            published=p.get("publishedAt", ""),
            extra={"upvotes": paper.get("upvotes"), "paper_id": pid,
                   "code": paper.get("githubRepo") or "", "project": paper.get("projectPage") or ""},
        ))
    return out


def fetch_cisa_kev(src: dict) -> list[Item]:
    data = _get(src["url"]).json()
    vulns = sorted(data.get("vulnerabilities", []), key=lambda v: v.get("dateAdded", ""), reverse=True)[:30]
    out = []
    for v in vulns:
        cve = v.get("cveID", "")
        out.append(Item(
            source=src["name"], tier=src["tier"],
            title=f"Actively exploited: {cve} in {v.get('vendorProject','')} {v.get('product','')}",
            url=f"https://nvd.nist.gov/vuln/detail/{cve}",
            summary=clean(f"{v.get('vulnerabilityName','')}. {v.get('shortDescription','')} "
                          f"Required action: {v.get('requiredAction','')} Due: {v.get('dueDate','')}"),
            published=(v.get("dateAdded", "") + "T00:00:00+00:00") if v.get("dateAdded") else "",
            extra={"ransomware": v.get("knownRansomwareCampaignUse")},
        ))
    return out


def _channel_id(src: dict) -> str:
    """UC... id of a YouTube channel, from config or read off its @handle page."""
    if src.get("channel_id"):
        return src["channel_id"]
    page = _get(f"https://www.youtube.com/{src['handle']}").text
    m = re.search(r'"(?:channelId|externalId)":"(UC[0-9A-Za-z_-]{22})"', page) or \
        re.search(r'youtube\.com/channel/(UC[0-9A-Za-z_-]{22})', page)
    if not m:
        raise RuntimeError(f"no channel id found for {src['handle']}")
    return m.group(1)


_AGO = re.compile(r"(\d+)\s+(second|minute|hour|day|week|month|year)s?\s+ago")
_AGO_SECS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800, "month": 2592000, "year": 31536000}


def _ago_iso(text: str) -> str:
    m = _AGO.search(text or "")
    if not m:
        return ""
    t = datetime.now(timezone.utc) - timedelta(seconds=int(m.group(1)) * _AGO_SECS[m.group(2)])
    return t.replace(microsecond=0).isoformat()


def _youtube_videos_page(src: dict) -> list[Item]:
    """Fallback when YouTube's RSS feed is down (it often answers 503): read the channel's
    Videos tab. Only full-length uploads are listed there (Shorts have their own tab).
    Handles both page layouts (videoRenderer and the newer lockupViewModel)."""
    page = _get(f"https://www.youtube.com/{src['handle']}/videos?hl=en&gl=US").text
    dec = lambda x: json.loads(f'"{x}"')
    out, seen = [], set()
    for m in re.finditer(r'"(?:videoId|contentId)":"([0-9A-Za-z_-]{11})"', page):
        vid = m.group(1)
        if vid in seen:
            continue
        chunk = page[m.end(): m.end() + 8000]
        t = (re.search(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', chunk)
             or re.search(r'"title":\{"content":"((?:[^"\\]|\\.)*)"', chunk))
        w = _AGO.search(chunk)
        if not t or not w:
            continue
        seen.add(vid)
        d = re.search(r'"descriptionSnippet":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', chunk)
        out.append(Item(
            source=src["name"], tier=src["tier"], title=clean(dec(t.group(1)), 200),
            url=f"https://www.youtube.com/watch?v={vid}", summary=clean(dec(d.group(1)), 600) if d else "",
            published=_ago_iso(w.group(0)), extra={"video_id": vid, "column": src.get("column", "video")},
        ))
        if len(out) >= 15:
            break
    if not out:
        hints = {k: page.count(k) for k in ("videoRenderer", "lockupViewModel", "consent", "videoId", " ago")}
        raise RuntimeError(f"no videos found on the Videos tab ({len(page)} bytes, {hints})")
    return out


def fetch_youtube(src: dict) -> list[Item]:
    """Latest full-length videos of a YouTube channel (its public RSS feed). Shorts are skipped."""
    try:
        feed = feedparser.parse(_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={_channel_id(src)}").content)
    except Exception as exc:
        print(f"YouTube feed failed for {src['name']} ({exc.__class__.__name__}); reading the Videos tab instead")
        return _youtube_videos_page(src)
    out = []
    for e in feed.entries[:15]:
        link = e.get("link") or ""
        vid = e.get("yt_videoid") or ""
        if not vid or "/shorts/" in link:
            continue
        desc = ""
        if e.get("media_group"):
            desc = e["media_group"][0].get("media_description", "")
        desc = desc or e.get("summary", "")
        out.append(Item(
            source=src["name"], tier=src["tier"], title=clean(e.get("title", ""), 200),
            url=f"https://www.youtube.com/watch?v={vid}", summary=clean(desc.split("\n\n")[0], 600),
            published=_iso(e.get("published_parsed") or e.get("updated_parsed")),
            extra={"video_id": vid, "column": src.get("column", "video")},
        ))
    return out


def fetch_gnews(src: dict) -> list[Item]:
    """Google News search (e.g. what named tech leaders said), kept only from trusted outlets.

    Each query becomes one Google News RSS search; the outlet is read from the entry's <source>.
    Stories are filed under src["category"] whatever the scorer calls them.
    """
    from urllib.parse import quote
    allow = src.get("outlets") or []
    out, seen = [], set()
    for q in src["queries"]:
        url = f"https://news.google.com/rss/search?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            feed = feedparser.parse(_get(url).content)
        except Exception as exc:  # one rate-limited query must not drop the whole section
            print(f"  {src['name']}: query skipped ({exc.__class__.__name__})")
            continue
        finally:
            time.sleep(1.5)  # be gentle with Google News between queries
        for e in feed.entries[:40]:
            outlet = e.get("source") or {}
            home, name = outlet.get("href", ""), outlet.get("title", "")
            if allow and not trusted(home, allow):
                continue
            title = clean(e.get("title", ""), 300)
            if name and title.endswith(" - " + name):
                title = title[: -len(name) - 3]
            if not e.get("link") or title.lower() in seen:
                continue
            seen.add(title.lower())
            out.append(Item(
                source=name or src["name"], tier=src["tier"], title=title, url=e["link"],
                summary="", published=_iso(e.get("published_parsed") or e.get("updated_parsed")),
                extra={"category": src.get("category"), "outlet": _domain(home), "via": "Google News"},
            ))
    out.sort(key=lambda i: i.published, reverse=True)
    return out[: src.get("max_items", 20)]


FETCHERS = {"gnews": fetch_gnews, "rss": fetch_rss, "hn": fetch_hn, "hf_papers": fetch_hf_papers, "cisa_kev": fetch_cisa_kev,
            "youtube": fetch_youtube}


def fetch_all(sources: list[dict], tiers: set[str]) -> tuple[list[Item], list[str]]:
    items, errors = [], []
    for src in sources:
        if src.get("tier", "fast") not in tiers:
            continue
        try:
            items.extend(FETCHERS[src["kind"]](src))
        except Exception as exc:  # one broken feed must never stop the rest
            errors.append(f"{src['name']}: {type(exc).__name__}: {exc}"[:200])
    return items, errors
