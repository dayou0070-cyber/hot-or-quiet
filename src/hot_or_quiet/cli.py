"""Command line interface for hot-or-quiet."""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .core import (
    DEFAULT_CONFIG,
    Topic,
    classify,
    parse_discourse,
    parse_feed,
    parse_v2ex,
    render_json,
    render_markdown,
)

USER_AGENT = f"hot-or-quiet/{__version__} (read-only forum digest)"


def load_config(path: str | None) -> dict[str, Any]:
    config = copy.deepcopy(DEFAULT_CONFIG)
    if not path:
        return config
    with open(path, encoding="utf-8") as fh:
        user = json.load(fh)
    if not isinstance(user, dict):
        raise ValueError("config must be a JSON object")
    config.update(user)
    return config


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "topics": {}}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("topics"), dict):
        raise ValueError(f"state file {path} is not a hot-or-quiet state file")
    return data


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def fetch_text(url: str, timeout: float = 15.0) -> str:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, application/rss+xml, application/atom+xml, */*",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def fetch_source(source: dict[str, Any]) -> list[Topic]:
    name = str(source.get("name") or source.get("url") or "source")
    kind = str(source.get("type") or "rss").lower()
    url = str(source.get("url") or "")
    if not url:
        raise ValueError(f"source {name!r} has no url")
    if kind == "discourse":
        endpoint = url if url.endswith(".json") else url.rstrip("/") + "/latest.json"
        return parse_discourse(json.loads(fetch_text(endpoint)), name, url)
    if kind == "v2ex":
        return parse_v2ex(json.loads(fetch_text(url)), name)
    if kind in ("rss", "atom", "feed"):
        return parse_feed(fetch_text(url), name)
    raise ValueError(f"source {name!r}: unknown type {kind!r} (use discourse, v2ex or rss)")


def demo_data(now: datetime) -> tuple[list[Topic], dict[str, Any]]:
    """Offline sample data so anyone can try the tool in one command."""
    topics = [
        Topic("Demo Forum", "1", "限时免费：某 AI 工具开放 3 天体验",
              "https://example.com/t/1", now - timedelta(hours=2),
              replies=8, views=640),
        Topic("Demo Forum", "2", "我把家里服务器的功耗降到了 12W，附完整配置",
              "https://example.com/t/2", now - timedelta(hours=5),
              replies=86, views=4200),
        Topic("Demo Forum", "3", "新模型实测：写代码到底快了多少",
              "https://example.com/t/3", now - timedelta(hours=20),
              replies=132, views=9800),
        Topic("Demo Forum", "4", "日常水帖：今天午饭吃什么",
              "https://example.com/t/4", now - timedelta(hours=1),
              replies=3, views=120),
    ]
    state = {"version": 1, "topics": {
        "Demo Forum:3": {
            "title": topics[2].title, "url": topics[2].url,
            "replies": 90, "views": 7000,
            "first_seen": (now - timedelta(hours=10)).isoformat(),
            "last_seen": (now - timedelta(minutes=30)).isoformat(),
            "last_reported": None,
        },
        "Demo Forum:4": {
            "title": topics[3].title, "url": topics[3].url,
            "replies": 2, "views": 100,
            "first_seen": (now - timedelta(minutes=30)).isoformat(),
            "last_seen": (now - timedelta(minutes=30)).isoformat(),
            "last_reported": None,
        },
    }}
    return topics, state


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hot-or-quiet",
        description="Forum digest that stays quiet unless a thread is new "
                    "and hot, warming up, or time-sensitive.")
    parser.add_argument("--version", action="version",
                        version=f"hot-or-quiet {__version__}")
    parser.add_argument("--config", help="JSON config file (see examples/config.json)")
    parser.add_argument("--state", default=".hot-or-quiet-state.json",
                        help="state file for dedupe/warming detection "
                             "(default: .hot-or-quiet-state.json)")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--demo", action="store_true",
                        help="run on built-in sample data, no network")
    parser.add_argument("--baseline", action="store_true",
                        help="record current threads without reporting them "
                             "(use once before scheduling)")
    parser.add_argument("--dry-run", action="store_true",
                        help="do not update the state file")
    parser.add_argument("--show-empty", action="store_true",
                        help="print a line even when nothing is hot "
                             "(default: print nothing)")
    parser.add_argument("--init", metavar="PATH",
                        help="write an example config to PATH and exit")
    parser.add_argument("--force", action="store_true",
                        help="allow --init to overwrite an existing file")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    now = datetime.now(timezone.utc)

    if args.init:
        target = Path(args.init)
        if target.exists() and not args.force:
            print(f"{target} already exists (use --force to overwrite)",
                  file=sys.stderr)
            return 2
        target.write_text(
            json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print(f"Wrote example config to {target}")
        return 0

    try:
        config = load_config(args.config)
        state_path = Path(args.state)
        state = load_state(state_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"hot-or-quiet: {exc}", file=sys.stderr)
        return 2

    errors: list[str] = []
    if args.demo:
        topics, state = demo_data(now)
    else:
        topics = []
        sources = config.get("sources") or []
        for source in sources:
            try:
                topics.extend(fetch_source(source))
            except (OSError, ValueError, json.JSONDecodeError,
                    urllib.error.URLError) as exc:
                errors.append(f"{source.get('name', '?')}: {exc}")
        if sources and len(errors) == len(sources):
            for error in errors:
                print(f"hot-or-quiet: {error}", file=sys.stderr)
            return 2

    thresholds = {}
    for s in config.get("sources") or []:
        options = {k: int(s[k]) for k in ("min_replies", "min_views") if k in s}
        if s.get("report_new"):
            options["report_new"] = True
        for k in ("include_keywords", "exclude_keywords"):
            if s.get(k):
                options[k] = list(s[k])
        thresholds[str(s.get("name"))] = options
    findings, new_state = classify(topics, state, config, now=now,
                                   source_thresholds=thresholds)

    if not args.dry_run and not args.demo:
        save_state(state_path, new_state)

    if args.baseline:
        print(f"Baseline recorded: {len(topics)} threads. "
              "Next runs report only new, warming or time-sensitive threads.")
        return 0

    for error in errors:
        print(f"hot-or-quiet: source failed, skipped — {error}", file=sys.stderr)

    if args.format == "json":
        sys.stdout.write(render_json(findings))
    else:
        output = render_markdown(findings, now=now)
        if output:
            sys.stdout.write(output)
        elif args.show_empty:
            print("Nothing hot right now.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
