# Contributing

Thanks for looking. mcptally is small on purpose, and one rule matters more than the rest:

**Nothing about the user may leave the process.** A change that exports more than the
allowlist in the README ("What is exported") needs a reason that is stronger than "it would be
useful", and it has to be added to the exporter and the collector config together. Report a
leak privately, see [`SECURITY.md`](SECURITY.md).

**Write issues, pull requests and comments in English**, so everyone can follow along.

## Setup

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

The collector and alert tests need Docker (`otelcol` and `promtool` run in containers) and are
skipped without it. CI runs on Python 3.10, 3.12 and 3.13.

## Good first contributions

- **A client marker.** Add `(marker, label)` to `DEFAULT_CLIENTS` in `src/mcptally/core.py`
  for an MCP client that identifies itself in its User-Agent or `clientInfo.name`, plus a test
  in `tests/test_mcptally.py`. Mention where you saw the marker. Order matters: the first
  marker found wins.
- **A setup report.** Tried it with another framework, transport or collector? Open an issue
  with what worked and what did not. A short "it worked with X" is useful too.
- **Docs.** If something in the README cost you more than five minutes, fix the sentence.

## Pull requests

- One change per pull request, with a test. A new exported attribute needs a test that shows
  the exporter drops it before the change and keeps it after.
- Add a line under "Unreleased" in `CHANGELOG.md`.
- Using mcptally in a real, running project? Add a row to [`USERS.md`](USERS.md).
