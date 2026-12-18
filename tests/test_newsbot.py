"""Unit tests for the newsbot (no network, no AI calls). Run: python -m unittest discover tests"""
import json
import unittest
from unittest import mock

import yaml

from newsbot import dedupe, enrich, issues, main, sources
from newsbot.sources import Item

CFG = yaml.safe_load(open("config.yaml"))


class Issues(unittest.TestCase):
    def test_issue_numbers_follow_ist_days(self):
        self.assertEqual(issues.issue_no("2026-12-17T00:00:00+00:00"), 1)
        self.assertEqual(issues.issue_no("2026-12-17T18:29:00+00:00"), 1)   # 23:59 IST
        self.assertEqual(issues.issue_no("2026-12-17T18:31:00+00:00"), 2)   # 00:01 IST next day
        self.assertEqual(issues.slug(2), "issue02")


class Dedupe(unittest.TestCase):
    def test_same_cve_is_same_story(self):
        a = dedupe.fingerprint("Critical flaw CVE-2026-1234 in Foo")
        b = dedupe.fingerprint("Foo patches CVE-2026-1234 after attacks")
        self.assertTrue(dedupe.same_story(a, b))

    def test_different_stories_stay_apart(self):
        a = dedupe.fingerprint("Mistral releases Nano and Flash models")
        b = dedupe.fingerprint("Kubernetes 1.38 released with 69 enhancements")
        self.assertFalse(dedupe.same_story(a, b))


class Trusted(unittest.TestCase):
    def test_subdomains_match(self):
        self.assertTrue(sources.trusted("https://economictimes.indiatimes.com/x", ["economictimes.indiatimes.com"]))
        self.assertTrue(sources.trusted("https://www.reuters.com/x", ["reuters.com"]))
        self.assertFalse(sources.trusted("https://reuters.com.evil.io/x", ["reuters.com"]))


GNEWS = """<?xml version="1.0"?><rss><channel>
<item><title>Nadella says agents will run Azure ops - Reuters</title><link>https://news.google.com/rss/articles/a</link>
<pubDate>Fri, 18 Dec 2026 04:00:00 GMT</pubDate><source url="https://www.reuters.com">Reuters</source></item>
<item><title>Some gossip - Random Blog</title><link>https://news.google.com/rss/articles/b</link>
<pubDate>Fri, 18 Dec 2026 05:00:00 GMT</pubDate><source url="https://randomblog.example">Random Blog</source></item>
</channel></rss>"""


class GoogleNews(unittest.TestCase):
    def test_keeps_trusted_outlets_and_forces_category(self):
        src = {"name": "Tech leaders in the news", "tier": "fast", "category": "Leaders & Strategy",
               "queries": ["q1"], "outlets": ["reuters.com"]}
        with mock.patch.object(sources, "_get", return_value=mock.Mock(content=GNEWS.encode())), \
             mock.patch.object(sources.time, "sleep"):
            out = sources.fetch_gnews(src)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].title, "Nadella says agents will run Azure ops")
        self.assertEqual(out[0].source, "Reuters")
        self.assertEqual(out[0].extra["category"], "Leaders & Strategy")

    def test_rate_limited_query_is_skipped_not_fatal(self):
        src = {"name": "Markets", "tier": "fast", "queries": ["q1", "q2"], "outlets": ["reuters.com"]}
        calls = [RuntimeError("429"), mock.Mock(content=GNEWS.encode())]
        with mock.patch.object(sources, "_get", side_effect=calls), mock.patch.object(sources.time, "sleep"):
            self.assertEqual(len(sources.fetch_gnews(src)), 1)

    def test_merge_uses_source_category(self):
        it = Item(source="Reuters", tier="fast", title="t", url="https://x/1", extra={"category": "Markets"})
        out = main.merge([it], {it.id: {"score": 7, "category": "AI/LLM", "hype": False, "why_it_matters": "w"}})
        self.assertEqual(out[0]["category"], "Markets")


class YouTube(unittest.TestCase):
    SRC = {"name": "India Global Review", "tier": "fast", "handle": "@IndiaGlobalReview", "channel_id": "UCx", "column": True}

    def test_videos_tab_old_layout(self):
        page = ('"videoRenderer":{"videoId":"abcdefghijk","title":{"runs":[{"text":"India \\u0026 EU deal"}]},'
                '"descriptionSnippet":{"runs":[{"text":"Desc"}]},"publishedTimeText":{"simpleText":"3 hours ago"}')
        with mock.patch.object(sources, "_get", return_value=mock.Mock(text=page)):
            out = sources._youtube_videos_page(self.SRC)
        self.assertEqual(out[0].title, "India & EU deal")
        self.assertEqual(out[0].extra["video_id"], "abcdefghijk")
        self.assertTrue(out[0].published)

    def test_videos_tab_new_layout(self):
        page = ('{"lockupViewModel":{"contentId":"zyxwvutsrqp","metadata":{"lockupMetadataViewModel":{"title":{"content":"Budget 2027"},'
                '"metadataParts":[{"text":{"content":"10K views"}},{"text":{"content":"2 days ago"}}]}}}')
        with mock.patch.object(sources, "_get", return_value=mock.Mock(text=page)):
            out = sources._youtube_videos_page(self.SRC)
        self.assertEqual(out[0].title, "Budget 2027")

    def test_rss_failure_falls_back_to_videos_tab(self):
        with mock.patch.object(sources, "_get", side_effect=RuntimeError("503")), \
             mock.patch.object(sources, "_youtube_videos_page", return_value=["ok"]) as fb:
            self.assertEqual(sources.fetch_youtube(self.SRC), ["ok"])
            fb.assert_called_once()


class Enrich(unittest.TestCase):
    def test_fills_details_and_points_once(self):
        stories = [{"title": "A", "url": "https://x/a", "found": "2026-12-18T01:00:00+00:00"},
                   {"title": "B", "url": "https://x/b", "found": "2026-12-18T02:00:00+00:00", "article": "column"}]
        answer = {"results": [{"i": 0, "details": "Details.", "points": ["one", "two", " "]}]}
        with mock.patch.object(enrich, "page_text", return_value="text"), \
             mock.patch.object(enrich, "ask", return_value=answer) as ask:
            self.assertEqual(enrich.enrich(stories, CFG), 1)
            self.assertEqual(stories[0]["points"], ["one", "two"])
            self.assertNotIn("details", stories[1])          # column articles are skipped
            enrich.enrich(stories, CFG)
            self.assertEqual(ask.call_count, 1)               # not asked again
        self.assertIn("details", main.SITE_FIELDS)

    def test_backend_failure_retries_next_run(self):
        stories = [{"title": "A", "url": "https://x/a"}]
        with mock.patch.object(enrich, "page_text", return_value=""), \
             mock.patch.object(enrich, "ask", side_effect=RuntimeError("no backend")):
            self.assertEqual(enrich.enrich(stories, CFG), 0)
        self.assertNotIn("points_tried", stories[0])


class Config(unittest.TestCase):
    def test_sections_present(self):
        names = {s["name"] for s in CFG["sources"]}
        for n in ("Tech leaders in the news", "India Special", "Markets", "India Global Review"):
            self.assertIn(n, names)
        self.assertNotIn("IGN India", names)

    def test_every_source_kind_has_a_fetcher(self):
        for s in CFG["sources"]:
            self.assertIn(s["kind"], sources.FETCHERS, s["name"])

    def test_site_never_shows_scores(self):
        from pathlib import Path
        html = Path("docs/index.html").read_text()
        self.assertNotIn('id="min"', html)
        self.assertNotIn("}/10", html)


if __name__ == "__main__":
    unittest.main()
