import copy
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hot_or_quiet.cli import demo_data, main
from hot_or_quiet.core import (
    DEFAULT_CONFIG,
    Topic,
    classify,
    normalize_title,
    parse_discourse,
    parse_feed,
    parse_v2ex,
    render_markdown,
)

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def topic(tid="1", title="A thread", replies=0, views=0, hours_ago=2,
          source="Forum", summary=""):
    return Topic(source, tid, title, f"https://example.com/t/{tid}",
                 NOW - timedelta(hours=hours_ago), replies=replies,
                 views=views, summary=summary)


def config(**overrides):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(overrides)
    return cfg


class ParserTests(unittest.TestCase):
    def test_discourse(self):
        data = {"topic_list": {"topics": [{
            "id": 42, "slug": "hello-world", "title": "Hello <b>world</b>",
            "posts_count": 31, "views": 2000, "like_count": 9,
            "created_at": "2026-12-16T10:00:00.000Z", "excerpt": "hi",
        }]}}
        [t] = parse_discourse(data, "LINUX DO", "https://linux.do")
        self.assertEqual(t.url, "https://linux.do/t/hello-world/42")
        self.assertEqual(t.replies, 30)
        self.assertEqual(t.views, 2000)
        self.assertEqual(t.title, "Hello world")

    def test_v2ex(self):
        data = [{"id": 7, "title": "T", "url": "https://www.v2ex.com/t/7",
                 "replies": 55, "created": 1765886400,
                 "node": {"title": "分享发现"}, "content": "body"}]
        [t] = parse_v2ex(data, "V2EX")
        self.assertEqual(t.replies, 55)
        self.assertIsNotNone(t.created_at)

    def test_rss_and_atom(self):
        rss = """<?xml version="1.0"?><rss version="2.0"><channel>
          <item><title>限时免费活动</title><link>https://example.com/1</link>
          <guid>g1</guid><pubDate>Wed, 16 Dec 2026 10:00:00 GMT</pubDate>
          <description>desc</description></item></channel></rss>"""
        [t] = parse_feed(rss, "NodeSeek")
        self.assertEqual(t.title, "限时免费活动")
        self.assertEqual(t.created_at.hour, 10)

        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry><title>Atom post</title>
          <link href="https://example.com/2"/>
          <id>a2</id><published>2026-12-16T09:00:00Z</published>
          <summary>s</summary></entry></feed>"""
        [t] = parse_feed(atom, "Blog")
        self.assertEqual(t.url, "https://example.com/2")


class ClassifyTests(unittest.TestCase):
    def test_new_hot_reported_quiet_ignored(self):
        topics = [topic("1", replies=50, views=3000),
                  topic("2", title="quiet", replies=2, views=50)]
        findings, state = classify(topics, {}, config(), now=NOW)
        self.assertEqual([f.topic.topic_id for f in findings], ["1"])
        self.assertIn("Forum:2", state["topics"])

    def test_second_run_stays_quiet(self):
        topics = [topic("1", replies=50, views=3000)]
        _, state = classify(topics, {}, config(), now=NOW)
        findings, _ = classify(topics, state, config(),
                               now=NOW + timedelta(minutes=30))
        self.assertEqual(findings, [])
        self.assertEqual(render_markdown(findings), "")

    def test_warming_up(self):
        # First sighting is below the hot threshold, so it stays quiet;
        # half an hour later it has jumped and gets reported as warming.
        first = [topic("1", replies=10, views=500)]
        findings, state = classify(first, {}, config(), now=NOW)
        self.assertEqual(findings, [])
        later = [topic("1", replies=45, views=1400)]
        findings, _ = classify(later, state, config(),
                               now=NOW + timedelta(minutes=30))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].reply_delta, 35)
        self.assertIn("warming up", findings[0].reasons)

    def test_cooldown_after_report(self):
        first = [topic("1", replies=50, views=3000)]
        findings, state = classify(first, {}, config(), now=NOW)
        self.assertEqual(len(findings), 1)
        jumped = [topic("1", replies=120, views=9000)]
        findings, state = classify(jumped, state, config(),
                                   now=NOW + timedelta(minutes=30))
        self.assertEqual(findings, [])  # still in cooldown
        jumped_more = [topic("1", replies=200, views=15000)]
        findings, _ = classify(jumped_more, state, config(),
                               now=NOW + timedelta(hours=7))
        self.assertEqual(len(findings), 1)

    def test_urgent_keyword_even_when_small(self):
        topics = [topic("1", title="限时免费，今晚截止", replies=3, views=100)]
        findings, _ = classify(topics, {}, config(), now=NOW)
        self.assertEqual(len(findings), 1)
        self.assertTrue(findings[0].reasons[0].startswith("time-sensitive"))

    def test_urgent_keyword_zero_reply_promo_ignored(self):
        topics = [topic("1", title="做了个免费小工具", replies=0, views=12)]
        findings, _ = classify(topics, {}, config(), now=NOW)
        self.assertEqual(findings, [])
        # A feed without metrics still reports on the keyword alone.
        feed_topic = topic("2", title="限时免费活动", replies=0, views=0)
        feed_topic.metrics_known = False
        topics = [feed_topic]
        findings, _ = classify(topics, {}, config(), now=NOW)
        self.assertEqual(len(findings), 1)

    def test_old_thread_not_new(self):
        topics = [topic("1", replies=500, views=99999, hours_ago=24 * 10)]
        findings, _ = classify(topics, {}, config(), now=NOW)
        self.assertEqual(findings, [])

    def test_include_and_exclude_keywords(self):
        topics = [topic("1", title="AI 工具分享", replies=50),
                  topic("2", title="AI 工具广告推广", replies=60)]
        cfg = config(include_keywords=["AI"], exclude_keywords=["广告"])
        findings, _ = classify(topics, {}, cfg, now=NOW)
        self.assertEqual([f.topic.topic_id for f in findings], ["1"])

    def test_cross_post_dedupe(self):
        topics = [
            topic("1", title="限时免费活动！", replies=40, source="A"),
            topic("9", title="限时免费活动", replies=25, source="B"),
        ]
        findings, _ = classify(topics, {}, config(), now=NOW)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].also_on, ["B"])

    def test_report_new_source(self):
        # Release/blog feeds: every new item is reported, then quiet.
        release = topic("v1", title="v0.2.0", source="Codex releases")
        release.metrics_known = False
        options = {"Codex releases": {"report_new": True}}
        findings, state = classify([release], {}, config(), now=NOW,
                                   source_thresholds=options)
        self.assertEqual(len(findings), 1)
        self.assertIn("new post", findings[0].reasons)
        findings, _ = classify([release], state, config(),
                               now=NOW + timedelta(minutes=30),
                               source_thresholds=options)
        self.assertEqual(findings, [])

    def test_per_source_exclude_keywords(self):
        nightly = topic("n1", title="Release v1.0-nightly.20261216",
                        source="Gemini CLI releases")
        nightly.metrics_known = False
        stable = topic("s1", title="Release v1.0", source="Gemini CLI releases")
        stable.metrics_known = False
        options = {"Gemini CLI releases": {
            "report_new": True, "exclude_keywords": ["nightly", "preview"]}}
        findings, _ = classify([nightly, stable], {}, config(), now=NOW,
                               source_thresholds=options)
        self.assertEqual([f.topic.topic_id for f in findings], ["s1"])

    def test_normalize_title(self):
        self.assertEqual(normalize_title("Hello, 世界！"), "hello世界")


class CliTests(unittest.TestCase):
    def test_demo_runs_offline(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--demo", "--dry-run"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("限时免费", text)
        self.assertIn("warming up", text)
        self.assertNotIn("午饭", text)

    def test_demo_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["--demo", "--dry-run", "--format", "json"])
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(len(data), 3)

    def test_demo_data_shape(self):
        topics, state = demo_data(NOW)
        self.assertEqual(len(topics), 4)
        self.assertIn("Demo Forum:3", state["topics"])


if __name__ == "__main__":
    unittest.main()
