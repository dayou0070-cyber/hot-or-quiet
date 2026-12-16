# hot-or-quiet

**A forum digest that stays quiet unless a thread is worth your attention.**

Most forum monitors report on a schedule, hot or not, and you learn to ignore
them. `hot-or-quiet` flips that: it checks public forum feeds and prints
**nothing** unless a thread is

- **new and hot** — first seen, already over your reply/view threshold;
- **warming up** — seen before, but replies/views jumped since the last check;
- **time-sensitive** — first seen and matching a keyword like 限时 / 免费 /
  抽奖 / free / giveaway / deadline, while it is still fresh.

The same thread cross-posted to several forums is merged into one line.
Output is Markdown (for chat/cron) or JSON (for scripts and agents).
Zero dependencies, Python 3.10+, read-only: no login, no posting, no scraping
behind a login wall — only public feeds and public JSON endpoints.

中文说明见下半部分。

## Try it in 30 seconds (no network, no install)

```bash
git clone https://github.com/dayou0070-cyber/hot-or-quiet.git
cd hot-or-quiet
PYTHONPATH=src python3 -m hot_or_quiet --demo
```

```text
## Hot threads — 2026-12-16 12:00 UTC

- **[Demo Forum] [新模型实测：写代码到底快了多少](https://example.com/t/3)**
  warming up · 132 replies · 9800 views · +42 replies since last check · +2800 views since last check · 20h ago
- **[Demo Forum] [我把家里服务器的功耗降到了 12W，附完整配置](https://example.com/t/2)**
  new and hot · 86 replies · 4200 views · 5h ago
- **[Demo Forum] [限时免费：某 AI 工具开放 3 天体验](https://example.com/t/1)**
  time-sensitive keyword: 限时 · 8 replies · 640 views · 2h ago
```

## Install

```bash
pip install .
hot-or-quiet --help
```

## Use

```bash
# 1. Write a config you can edit (sources, keywords, thresholds)
hot-or-quiet --init config.json

# 2. Record what is already there, so the first real run is not a flood
hot-or-quiet --config config.json --baseline

# 3. Check. Prints a digest only when something is hot; otherwise silent.
hot-or-quiet --config config.json

# JSON for scripts / agents
hot-or-quiet --config config.json --format json
```

Run it from cron every 30 minutes and only forward stdout when it is
non-empty — that is the whole point:

```cron
*/30 * * * * cd ~/hot-or-quiet && .venv/bin/hot-or-quiet --config config.json >> digest.md
```

## Sources

| type | reads | reply/view counts |
| --- | --- | --- |
| `discourse` | `<base>/latest.json` (LINUX DO and any Discourse forum) | yes |
| `v2ex` | V2EX public topics API (`latest.json` / `hot.json`) | yes |
| `rss` | any RSS 2.0 / Atom feed (NodeSeek, blogs, …) | no — keyword rules only |

Default config watches LINUX DO, V2EX and NodeSeek. Add your own forums in
`config.json`; per-source `min_replies` / `min_views` let a small forum use a
lower bar than a big one.

Anything with a public RSS/Atom feed can be a source. Set
`"report_new": true` on a source to report every new item — that turns it
into a release/blog watcher. `examples/config-ai-watch.json` is a ready-made
example: the three forums above, plus the Naixi forum RSS and the GitHub
release feeds of Codex, Claude Code, Gemini CLI, OpenCode, Cline, Ollama,
ComfyUI, the OpenAI Python SDK and yt-dlp, so a new version shows up in the
same digest as a hot thread. Per-source `exclude_keywords` keeps nightly /
preview builds out of the digest.

## How "hot" is decided

- First sighting + replies/views over threshold + younger than
  `max_age_hours` (72) → **new and hot**.
- First sighting + urgent keyword + younger than `urgent_max_age_hours` (48)
  → **time-sensitive**, even with few replies. Free/limited offers die young.
- Known thread + reply jump ≥ `warming_min_reply_delta` (15) or view jump ≥
  `warming_min_view_delta` (800) since the previous run, at most once per
  `cooldown_hours` (6) → **warming up**.
- `include_keywords` / `exclude_keywords` filter by title + summary.
- State (`.hot-or-quiet-state.json`) remembers what was seen, so a thread is
  never reported twice for the same reason.

## Be a good citizen

- Poll politely: every 15–30 minutes is plenty. Do not hammer small forums.
- Only public feeds/endpoints are read. Respect each site's terms; if a site
  asks you to stop, stop.
- One source failing (blocked, down, moved) is reported on stderr and skipped;
  the rest still run.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Roadmap

- Webhook / Telegram delivery helpers
- More source types (Hacker News, Reddit public JSON)
- Per-keyword thresholds (e.g. "AI" needs fewer replies than "VPS")

## License

MIT. See [LICENSE](LICENSE).

---

# 中文说明

**只在帖子值得看的时候才说话的论坛热帖摘要工具。**

普通监控是到点就报，没热帖也报一堆，最后你就懒得看了。`hot-or-quiet`
反过来：检查公开论坛源，**没事就什么都不输出**，只有三种情况才报：

- **新帖已热**：第一次见到，回复/浏览已过你设的门槛；
- **正在升温**：见过，但自上次检查以来回复/浏览涨了一大截；
- **时效福利**：第一次见到且命中 限时/免费/抽奖/羊毛 等关键词，还新鲜。

同一帖子跨站转发会合并成一条。输出 Markdown 或 JSON。零依赖，
Python 3.10+，只读公开 RSS 和公开 JSON 接口，不登录、不发帖。

## 快速试用（不用联网、不用安装）

```bash
git clone https://github.com/dayou0070-cyber/hot-or-quiet.git
cd hot-or-quiet
PYTHONPATH=src python3 -m hot_or_quiet --demo
```

## 正式使用

```bash
pip install .
hot-or-quiet --init config.json      # 生成可改的配置：来源、关键词、门槛
hot-or-quiet --config config.json --baseline   # 先记录存量，避免第一次刷屏
hot-or-quiet --config config.json    # 之后每次检查，没热帖就静默
```

默认盯 LINUX DO、V2EX、NodeSeek，可在 `config.json` 里加自己的论坛，
每个站可以单独设 `min_replies` / `min_views` 门槛（小站门槛低、大站门槛高）。
任何公开 RSS/Atom 都能加；给来源设 `"report_new": true` 就变成
「有新内容就报」，适合盯软件发布和博客。`examples/config-ai-watch.json`
是现成例子：四站论坛 + Codex、Claude Code、Gemini CLI、OpenCode、Cline、
Ollama、ComfyUI、OpenAI SDK、yt-dlp 的 GitHub 发布源（nightly/preview
版已用 per-source `exclude_keywords` 过滤掉，只报正式版）。

挂到 cron 每 30 分钟跑一次，有输出才转发，就是它的完整用法。
请礼貌轮询（15–30 分钟一次足够），遵守各站规则。

## 许可证

MIT，见 [LICENSE](LICENSE)。
