# Contributing

Thanks for helping make hot-or-quiet better.

- Bug reports: include the source type (`discourse` / `v2ex` / `rss`), the
  config you used (remove anything private), and the exact output.
- New source types are welcome if they read a **public** feed or endpoint.
  No login automation, no CAPTCHA bypass, no posting.
- Keep it zero-dependency and Python 3.10+ standard library only.
- Add a test for every behavior change:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
