"""Unit tests for the newsbot (no network, no AI calls). Run: python -m unittest discover tests"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from newsbot import backup, dedupe, enrich, issues, main, picks, podcast, sources, state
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


class Picks(unittest.TestCase):
    def _st(self):
        now = state.now().isoformat()
        arch = [{"id": f"s{n}", "title": f"Story {n}", "url": f"https://x.dev/{n}", "category": c, "score": 9 - n,
                 "found": now, "why_it_matters": "why", "summary": "pip install thing"} for n, c in
                enumerate(["Tools & Releases", "AI/LLM", "Cloud", "Machine Learning"])]
        return {"archive": arch}

    def fake_ask(self, system, prompt, schema, cfg):
        if "Tool of the Day" in system:
            return {"i": 0, "name": "Thing", "what": "A tool.", "try_it": "pip install thing", "link": "", "why": "Fast."}
        if "three short lines" in system:
            return {"lines": ["a", "b", "c", "d"]}
        return {"bullets": [{"text": "one", "story": 0}, {"text": "- two", "story": 1}, {"text": "three", "story": 9}, {"text": "four", "story": 2}]}

    def test_daily_picks_brief_and_history(self):
        st = self._st()
        paper = Item(source="HF", tier="research", title="P", url="https://hf.co/papers/1", summary="abs",
                     extra={"paper_id": "2512.1", "upvotes": 5, "code": "https://github.com/a/b"})
        with mock.patch.object(picks, "ask", side_effect=self.fake_ask), mock.patch.object(picks, "page_text", return_value=""):
            picks.update([paper], st, {})
        p = st["picks"]
        self.assertEqual(p["tool"]["name"], "Thing")
        self.assertEqual(p["tool"]["link"], "https://x.dev/0")          # empty link falls back to the story
        self.assertEqual(p["paper"]["lines"], ["a", "b", "c"])
        self.assertEqual(p["paper"]["code"], "https://github.com/a/b")
        self.assertEqual(p["tldr"], [{"text": "one", "id": "s0"}, {"text": "two", "id": "s1"}, {"text": "three", "id": ""}])
        self.assertIn(str(p["issue"]), p["history"])
        with mock.patch.object(picks, "ask", side_effect=AssertionError("asked again")):
            picks.update([paper], st, {})                               # same day, same top stories: no new calls

    def test_failed_pick_never_stops_the_run(self):
        st = self._st()
        with mock.patch.object(picks, "ask", side_effect=KeyError("boom")), mock.patch.object(picks, "page_text", return_value=""):
            picks.update([], st, {})
        self.assertIsNone(st["picks"]["tool"])


class Podcast(unittest.TestCase):
    SEGS = [{"speaker": "A", "text": "Welcome to issue two.", "story": -1},
            {"speaker": "A", "text": "First, story zero.", "story": 0},
            {"speaker": "B", "text": "Which matters because.", "story": 0},
            {"speaker": "C", "text": "Then story one.", "story": 1},
            {"speaker": "A", "text": "Signal over noise.", "story": 42}]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(podcast, "AUDIO", Path(self.tmp.name))
        p.start(); self.addCleanup(p.stop); self.addCleanup(self.tmp.cleanup)
        b = mock.patch.object(backup, "FILE", Path(self.tmp.name) / "backups.json")
        b.start(); self.addCleanup(b.stop)

    def test_script_chapters(self):
        st = Picks._st(Picks())
        today = issues.issue_no(state.now().isoformat())
        with mock.patch.object(podcast, "ask", return_value={"segments": self.SEGS}):
            ep = podcast.write_script(st, {}, today)
        self.assertEqual([s["id"] for s in ep["segments"]], ["", "s0", "s0", "s1", ""])
        self.assertEqual(ep["segments"][3]["speaker"], "A")             # unknown host falls back to the lead
        self.assertTrue(ep["final"])

    def test_every_story_of_the_day_is_covered(self):
        now = state.now().isoformat()
        cats = ["Cyber Security", "Cyber Security", "AI/LLM", "Leaders & Strategy", "Tools & Releases", "Cloud",
                "AI Security", "Machine Learning", "Research", "Markets", "India Special"]
        st = {"archive": [{"id": f"s{n}", "title": f"S{n}", "category": c, "score": 10 - n * .5, "found": now}
                          for n, c in enumerate(cats)] + [{"id": "igr", "title": "IGR", "category": "IGR India",
                                                            "article": True, "score": 9, "found": now}]}
        top, deep = podcast._top(st, issues.issue_no(now))
        self.assertEqual({e["id"] for e in top}, {e["id"] for e in st["archive"]})   # nothing missed
        self.assertEqual(deep, podcast.DEEP)
        lead = top[:deep]
        self.assertNotIn("secur", lead[0]["category"].lower())                   # security never leads
        self.assertEqual(sum("secur" in e["category"].lower() for e in lead), 1)  # at most one told in depth
        self.assertFalse(any(e.get("article") or e["category"] == "Leaders & Strategy" for e in lead))

    def test_one_episode_a_day_recorded_in_the_evening(self):
        st = Picks._st(Picks())
        day = issues.datetime(2026, 12, 18, tzinfo=issues.timezone.utc)
        afternoon, evening = day.replace(hour=9), day.replace(hour=14, minute=40)   # 2:30 PM and 8:10 PM IST
        for e in st["archive"]:
            e["found"] = day.replace(hour=3).isoformat()
        with mock.patch.object(podcast, "_model", return_value=None):
            with mock.patch.object(podcast, "ask", side_effect=AssertionError("too early")):
                podcast.update(st, {}, afternoon)
            with mock.patch.object(podcast, "ask", return_value={"segments": self.SEGS}) as ask:
                podcast.update(st, {}, evening)
                self.assertEqual(ask.call_count, 1)
            with mock.patch.object(podcast, "ask", side_effect=AssertionError("asked twice")):
                (podcast.AUDIO / "issue02.json").write_text(json.dumps({**podcast._saved(2), "audio": "https://x/a.mp3"}))
                podcast.update(st, {}, evening.replace(hour=15, minute=50))         # 9:20 PM backup run
        self.assertTrue(podcast._saved(2)["final"])

    def test_no_voice_model_means_script_only(self):
        with mock.patch.object(podcast, "_model", return_value=None):
            self.assertIsNone(podcast.synth({"issue": 2, "segments": []}))

    def _ep(self, n, audio=True):
        ep = {"issue": n, "final": True, "hosts": {"A": "Mira", "B": "Dev"}, "duration": 60,
              "segments": [{"speaker": "A", "text": "Hi.", "id": "", "t": 0}, {"speaker": "B", "text": "News.", "id": "x", "t": 3}],
              "stories": [{"id": "x", "title": "X"}], "audio": f"https://gh/releases/download/audio/issue{n:02d}-a.mp3" if audio else ""}
        (podcast.AUDIO / f"issue{n:02d}.json").write_text(json.dumps(ep))
        return ep

    def test_backup_takes_only_episodes_older_than_two_weeks(self):
        for n in (1, 2, 3, 20):
            self._ep(n)
        self.assertEqual([e["issue"] for e in backup.due([], 17)], [1, 2, 3])
        self.assertEqual(backup.due([{"status": "waiting", "created": "2026-12-01T00:00:00+00:00"}], 17), [])
        recent = issues.datetime.now(issues.timezone.utc).isoformat()
        self.assertEqual(backup.due([{"status": "downloaded", "created": recent}], 17), [])   # at most one zip a week

    def test_files_deleted_only_after_the_zip_is_downloaded(self):
        self._ep(1); self._ep(2)
        gh = mock.Mock()
        zips = [{"name": "z.zip", "id": 9, "download_count": 0}]
        mp3s = [{"name": "issue01-a.mp3", "id": 1}, {"name": "issue02-a.mp3", "id": 2}]
        gh.assets.side_effect = lambda tag: zips if tag == backup.RELEASE else mp3s
        rows = [{"name": "z.zip", "issues": [1, 2], "status": "waiting", "created": "x", "notice": 5}]
        backup.confirm(gh, rows)
        gh.delete_asset.assert_not_called()
        self.assertEqual(rows[0]["status"], "waiting")
        zips[0]["download_count"] = 1
        backup.confirm(gh, rows)
        self.assertEqual(sorted(c.args[0] for c in gh.delete_asset.call_args_list), [1, 2, 9])
        self.assertEqual(rows[0]["status"], "downloaded")
        self.assertEqual(podcast._saved(1)["archived"], "z.zip")
        self.assertEqual(podcast._saved(1)["audio"], "")
        idx = json.loads((podcast.AUDIO / "index.json").read_text())
        self.assertTrue(all(e.get("archived") for e in idx))                  # still listed, marked archived
        txt = backup._script_txt(self._ep(1))
        self.assertIn("0:03  X", txt)                                         # chapter times in the zip's script
        self.assertIn("Dev: News.", txt)

    def test_missing_zip_keeps_the_episodes(self):
        self._ep(1)
        gh = mock.Mock()
        gh.assets.side_effect = lambda tag: []
        rows = [{"name": "z.zip", "issues": [1], "status": "waiting", "created": "x"}]
        backup.confirm(gh, rows)
        gh.delete_asset.assert_not_called()
        self.assertEqual(rows[0]["status"], "missing")
        self.assertTrue(podcast._saved(1)["audio"])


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
