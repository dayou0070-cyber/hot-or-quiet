"""Core logic for hot-or-quiet.

A forum digest that stays quiet unless a thread is new and hot,
warming up fast, or time-sensitive. Read-only: it only reads public
feeds and public JSON endpoints, never logs in and never posts.
"""

from __future__ import annotations

import html
import json
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterable
from urllib.parse import urljoin

DEFAULT_URGENT_KEYWORDS = [
    "限时", "截止", "免费", "福利", "抽奖", "羊毛", "优惠码", "兑换码",
    "free", "giveaway", "deadline", "limited time", "coupon", "promo code",
]

DEFAULT_CONFIG: dict[str, Any] = {
    "sources": [
        {"name": "LINUX DO", "type": "discourse", "url": "https://linux.do",
         "min_replies": 30, "min_views": 1500},
        {"name": "V2EX", "type": "v2ex",
         "url": "https://www.v2ex.com/api/topics/latest.json",
         "min_replies": 20, "min_views": 0},
        {"name": "NodeSeek", "type": "rss", "url": "https://rss.nodeseek.com/",
         "min_replies": 0, "min_views": 0},
    ],
    "include_keywords": [],
    "exclude_keywords": [],
    "urgent_keywords": DEFAULT_URGENT_KEYWORDS,
    "min_replies": 20,
    "min_views": 1000,
    "warming_min_reply_delta": 15,
    "warming_min_view_delta": 800,
    "max_age_hours": 72,
    "urgent_max_age_hours": 48,
    "urgent_min_replies": 3,
    "urgent_min_views": 300,
    "warming_max_age_hours": 168,
    "cooldown_hours": 6,
    "limit": 20,
}


@dataclass
class Topic:
    source: str
    topic_id: str
    title: str
    url: str
    created_at: datetime | None = None
    replies: int = 0
    views: int = 0
    likes: int = 0
    summary: str = ""
    # False for RSS/Atom feeds, which carry no reply/view counts at all.
    metrics_known: bool = True

    @property
    def key(self) -> str:
        return f"{self.source}:{self.topic_id or self.url}"


@dataclass
class Finding:
    topic: Topic
    reasons: list[str] = field(default_factory=list)
    reply_delta: int = 0
    view_delta: int = 0
    also_on: list[str] = field(default_factory=list)
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        t = self.topic
        return {
            "source": t.source,
            "title": t.title,
            "url": t.url,
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "replies": t.replies,
            "views": t.views,
            "likes": t.likes,
            "reply_delta": self.reply_delta,
            "view_delta": self.view_delta,
            "reasons": self.reasons,
            "also_on": self.also_on,
            "score": round(self.score, 2),
        }


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def clean_text(raw: str | None, limit: int = 300) -> str:
    if not raw:
        return ""
    text = html.unescape(_TAG_RE.sub(" ", raw))
    text = _WS_RE.sub(" ", text).strip()
    return text[:limit]


def parse_datetime(value: Any) -> datetime | None:
    """Parse ISO-8601, RFC-822, or epoch seconds into an aware datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if text.isdigit():
        return parse_datetime(int(text))
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(text)
        if dt is not None:
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass
    return None


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_discourse(data: dict[str, Any], source: str, base_url: str) -> list[Topic]:
    """Parse a Discourse /latest.json (or /top.json, /hot.json) payload."""
    topics = []
    for item in (data.get("topic_list") or {}).get("topics") or []:
        if item.get("pinned") and item.get("category_id") is None:
            continue
        slug = item.get("slug") or "topic"
        topic_id = str(item.get("id") or "")
        url = urljoin(base_url.rstrip("/") + "/", f"t/{slug}/{topic_id}")
        topics.append(Topic(
            source=source,
            topic_id=topic_id,
            title=clean_text(item.get("title")),
            url=url,
            created_at=parse_datetime(item.get("created_at")),
            # posts_count includes the opening post; replies = posts - 1.
            replies=max(0, _int(item.get("posts_count")) - 1),
            views=_int(item.get("views")),
            likes=_int(item.get("like_count")),
            summary=clean_text(item.get("excerpt")),
        ))
    return [t for t in topics if t.title]


def parse_v2ex(data: list[dict[str, Any]], source: str) -> list[Topic]:
    """Parse the V2EX public topics API (latest / hot)."""
    topics = []
    for item in data or []:
        node = (item.get("node") or {}).get("title") or ""
        topics.append(Topic(
            source=source,
            topic_id=str(item.get("id") or ""),
            title=clean_text(item.get("title")),
            url=str(item.get("url") or ""),
            created_at=parse_datetime(item.get("created")),
            replies=_int(item.get("replies")),
            summary=clean_text(f"{node} {item.get('content') or ''}"),
        ))
    return [t for t in topics if t.title and t.url]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(elem: ET.Element, names: Iterable[str]) -> str:
    wanted = set(names)
    for child in elem:
        if _local(child.tag) in wanted:
            if _local(child.tag) == "link" and child.get("href"):
                return child.get("href") or ""
            return (child.text or "").strip()
    return ""


def parse_feed(xml_text: str, source: str) -> list[Topic]:
    """Parse an RSS 2.0 or Atom feed. Feeds rarely carry reply/view
    counts, so those stay 0 and such sources rely on keyword rules."""
    root = ET.fromstring(xml_text)
    topics = []
    for elem in root.iter():
        if _local(elem.tag) not in ("item", "entry"):
            continue
        title = clean_text(_child_text(elem, ["title"]))
        url = _child_text(elem, ["link"]).strip()
        if not title or not url:
            continue
        topics.append(Topic(
            source=source,
            topic_id=_child_text(elem, ["guid", "id"]).strip() or url,
            title=title,
            url=url,
            created_at=parse_datetime(
                _child_text(elem, ["pubdate", "published", "updated", "date"])),
            summary=clean_text(
                _child_text(elem, ["description", "summary", "content"])),
            metrics_known=False,
        ))
    return topics


# --------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------

def normalize_title(title: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", title.lower())


def _matches_any(text: str, keywords: Iterable[str]) -> str | None:
    low = text.lower()
    for kw in keywords:
        if kw and kw.lower() in low:
            return kw
    return None


def _age_hours(topic: Topic, now: datetime) -> float | None:
    if topic.created_at is None:
        return None
    return (now - topic.created_at).total_seconds() / 3600.0


def classify(
    topics: list[Topic],
    state: dict[str, Any],
    config: dict[str, Any],
    now: datetime | None = None,
    source_thresholds: dict[str, dict[str, int]] | None = None,
) -> tuple[list[Finding], dict[str, Any]]:
    """Decide what is worth reporting and return (findings, new_state).

    A topic is reported when it is:
      * urgent  - first seen, matches a time-sensitive keyword, still fresh;
      * new     - first seen and already hot (replies/views over threshold);
      * warming - seen before, but replies/views jumped since the last run.
    Everything else stays quiet.
    """
    now = now or datetime.now(timezone.utc)
    old_topics: dict[str, Any] = (state or {}).get("topics") or {}
    new_topics: dict[str, Any] = dict(old_topics)
    findings: list[Finding] = []

    include = config.get("include_keywords") or []
    exclude = config.get("exclude_keywords") or []
    urgent_keywords = config.get("urgent_keywords") or []
    cooldown = timedelta(hours=float(config.get("cooldown_hours", 6)))

    for topic in topics:
        prev = old_topics.get(topic.key)
        entry = {
            "title": topic.title,
            "url": topic.url,
            "replies": topic.replies,
            "views": topic.views,
            "first_seen": (prev or {}).get("first_seen") or now.isoformat(),
            "last_seen": now.isoformat(),
            "last_reported": (prev or {}).get("last_reported"),
        }
        new_topics[topic.key] = entry

        thresholds = (source_thresholds or {}).get(topic.source, {})
        haystack = f"{topic.title} {topic.summary}"
        source_include = thresholds.get("include_keywords") or []
        if include and not _matches_any(haystack, include):
            continue
        if source_include and not _matches_any(haystack, source_include):
            continue
        if _matches_any(haystack, exclude):
            continue
        # Per-source excludes, e.g. skip "nightly" builds of one tool
        # without hiding the word everywhere else.
        if _matches_any(topic.title, thresholds.get("exclude_keywords") or []):
            continue
        min_replies = thresholds.get("min_replies", config.get("min_replies", 20))
        min_views = thresholds.get("min_views", config.get("min_views", 1000))
        age = _age_hours(topic, now)
        reasons: list[str] = []
        reply_delta = view_delta = 0

        if prev is None:
            # Sources like release feeds / blogs: every new item matters.
            if thresholds.get("report_new") and (
                    age is None or age <= config.get("max_age_hours", 72)):
                reasons.append("new post")
            urgent_kw = _matches_any(topic.title, urgent_keywords)
            # A keyword alone is not enough when the source gives us
            # metrics: "免费" in a zero-reply self-promo post is noise.
            # Feeds without metrics (replies == views == 0) pass on the
            # keyword alone.
            urgent_ok = (not topic.metrics_known
                         or topic.replies >= config.get("urgent_min_replies", 3)
                         or topic.views >= config.get("urgent_min_views", 300))
            if (urgent_kw and urgent_ok
                    and (age is None or age <= config.get("urgent_max_age_hours", 48))):
                reasons.append(f"time-sensitive keyword: {urgent_kw}")
            hot = (
                (min_replies and topic.replies >= min_replies)
                or (min_views and topic.views >= min_views)
            )
            if hot and (age is None or age <= config.get("max_age_hours", 72)):
                reasons.append("new and hot")
        else:
            reply_delta = max(0, topic.replies - _int(prev.get("replies")))
            view_delta = max(0, topic.views - _int(prev.get("views")))
            warming = (
                reply_delta >= config.get("warming_min_reply_delta", 15)
                or view_delta >= config.get("warming_min_view_delta", 800)
            )
            last_reported = parse_datetime(prev.get("last_reported"))
            cooled = last_reported is None or (now - last_reported) >= cooldown
            fresh_enough = age is None or age <= config.get("warming_max_age_hours", 168)
            if warming and cooled and fresh_enough:
                reasons.append("warming up")

        if not reasons:
            continue

        entry["last_reported"] = now.isoformat()
        score = (
            topic.replies
            + math.log10(topic.views + 1) * 10
            + reply_delta * 2
            + math.log10(view_delta + 1) * 10
            + (50 if any(r.startswith("time-sensitive") for r in reasons) else 0)
        )
        findings.append(Finding(
            topic=topic, reasons=reasons,
            reply_delta=reply_delta, view_delta=view_delta, score=score,
        ))

    findings = _dedupe(findings)
    findings.sort(key=lambda f: f.score, reverse=True)
    limit = int(config.get("limit", 20) or 20)
    return findings[:limit], {"version": 1, "topics": new_topics}


def _dedupe(findings: list[Finding]) -> list[Finding]:
    """Merge the same thread cross-posted to several sources."""
    by_title: dict[str, Finding] = {}
    for finding in findings:
        key = normalize_title(finding.topic.title)
        existing = by_title.get(key)
        if existing is None:
            by_title[key] = finding
            continue
        keep, drop = (existing, finding) if existing.score >= finding.score else (finding, existing)
        keep.also_on = sorted(set(keep.also_on + [drop.topic.source] + drop.also_on))
        for reason in drop.reasons:
            if reason not in keep.reasons:
                keep.reasons.append(reason)
        by_title[key] = keep
    return list(by_title.values())


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def _age_label(topic: Topic, now: datetime) -> str:
    age = _age_hours(topic, now)
    if age is None:
        return ""
    if age < 1:
        return f"{max(1, int(age * 60))}m ago"
    if age < 48:
        return f"{age:.0f}h ago"
    return f"{age / 24:.0f}d ago"


def render_markdown(findings: list[Finding], now: datetime | None = None) -> str:
    """Render a digest. No findings -> empty string (stay quiet)."""
    if not findings:
        return ""
    now = now or datetime.now(timezone.utc)
    lines = [f"## Hot threads — {now.strftime('%Y-%m-%d %H:%M UTC')}", ""]
    for f in findings:
        t = f.topic
        stats = []
        if t.replies:
            stats.append(f"{t.replies} replies")
        if t.views:
            stats.append(f"{t.views} views")
        if f.reply_delta:
            stats.append(f"+{f.reply_delta} replies since last check")
        if f.view_delta:
            stats.append(f"+{f.view_delta} views since last check")
        age = _age_label(t, now)
        if age:
            stats.append(age)
        also = f" (also on {', '.join(f.also_on)})" if f.also_on else ""
        lines.append(f"- **[{t.source}] [{t.title}]({t.url})**{also}")
        lines.append(f"  {'; '.join(f.reasons)}"
                     + (f" · {' · '.join(stats)}" if stats else ""))
    return "\n".join(lines) + "\n"


def render_json(findings: list[Finding]) -> str:
    return json.dumps([f.to_dict() for f in findings],
                      ensure_ascii=False, indent=2) + "\n"
