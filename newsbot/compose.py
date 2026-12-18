"""Columns: turn a news video (India Global Review with Palki Sharma) or a web story (IGN India)
into a short written article.

The article is written in Claude's own words from the video's transcript (or, if YouTube
won't give a transcript, its title and description), credits the channel and links to the
video. It is a summary, not a copy: no long quotes from the transcript.
"""
from __future__ import annotations

from .scoring import ask
from .sources import Item, page_description

TAGS = ["Geopolitics", "Diplomacy", "Economy", "Trade", "Defence", "Energy", "Tech & AI",
        "Politics", "Society", "Climate", "Other"]
WEB_TAGS = ["Games", "Game Review", "Film", "TV & Streaming", "Anime", "Comics", "Tech & Gadgets",
            "Esports", "Deals", "Other"]


def schema(tags: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "tag": {"type": "string", "enum": tags},
            "headline": {"type": "string"},
            "article": {"type": "string"},
            "why_it_matters": {"type": "string"},
        },
        "required": ["tag", "headline", "article", "why_it_matters"],
        "additionalProperties": False,
    }


SYSTEM = """You are a sub-editor at a calm, factual newspaper. You turn one news video into a
short written article for an Indian engineer who wants to stay informed about the world.
Rules:
- headline: plain and specific, max 12 words, no clickbait, no ALL CAPS.
- article: 120 to 180 words in 2 or 3 short paragraphs (separate them with a blank line). Your own
  words. State what happened, the key facts and numbers given, and the context. Keep the
  host's opinions clearly labelled as the channel's view ("the programme argues ...").
  No direct quotes longer than 10 words. Drop rhetoric, sensational framing and calls to subscribe.
- why_it_matters: one plain sentence, max 30 words, on why this matters to India or the reader.
- tag: the single best topic.
Use only what is in the material given. If it is thin, write a shorter article; never invent facts.
Never mention the material, the transcript or what is missing from it: just report what is known."""

WEB_SYSTEM = """You are a sub-editor at a calm, factual newspaper. You turn one games/entertainment
story from IGN India into a short brief for an Indian reader.
Rules:
- headline: plain and specific, max 12 words, no clickbait, no ALL CAPS.
- article: 50 to 120 words in 1 or 2 short paragraphs (blank line between). Your own words: what was
  announced or reviewed, when and where it is available in India, price or date if given.
  Reviews: give the verdict as IGN's view ("IGN calls it ..."). No quotes longer than 10 words.
- why_it_matters: one plain sentence, max 25 words, on who should care and why.
- tag: the single best topic.
Use only what is in the material given. If it is thin, write a shorter brief; never invent facts."""


def transcript(video_id: str, limit: int = 18000) -> str:
    """The video's captions as plain text, or "" if YouTube refuses (it often blocks cloud servers)."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=["en", "en-IN", "en-GB", "hi"])
        return " ".join(s.text for s in fetched).replace("\n", " ")[:limit]
    except Exception as exc:  # blocked, no captions, library changed: fall back to the description
        print(f"transcript unavailable for {video_id} ({type(exc).__name__})")
        return ""


def compose(item: Item, cfg: dict, column: str) -> dict | None:
    """Return a site story dict for this video or web story, or None if no AI backend could write it."""
    if item.extra.get("video_id"):
        text = transcript(item.extra["video_id"])
        material = (f"Channel: {item.source}\nVideo title: {item.title}\nDescription: {item.summary}\n\n"
                    + (f"Transcript:\n{text}" if text else "Transcript: (not available; write only from the title and description)"))
        system, tags = SYSTEM, TAGS
    else:
        text = ""
        desc = page_description(item.url)
        material = (f"Publisher: {item.source}\nTitle: {item.title}\nFeed summary: {item.summary}\n"
                    f"Page description: {desc}")
        system, tags = WEB_SYSTEM, WEB_TAGS
    try:
        out = ask(system, material, schema(tags), cfg)
    except RuntimeError as exc:
        print(f"could not write article for {item.url}: {exc}")
        return None
    d = item.to_dict()
    d.update({
        "title": out["headline"].strip() or item.title,
        "category": column,
        "score": 6,                       # its own column: shown in the wire, never the lead
        "hype": False,
        "why_it_matters": out["why_it_matters"].strip(),
        "article": out["article"].strip(),
        "extra": {**item.extra, "tag": out["tag"], "orig_title": item.title, "from_transcript": bool(text)},
    })
    return d
