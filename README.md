# repo-radar

Snapshot an org's (or user's) public GitHub repos into a local **SQLite**
database — then track stars, forks, open issues, and language mix over time
without re-querying the API.

The motivation: GitHub's REST API is great for a one-off check, but if you
want "how much has this org grown this quarter?" or "which of their repos is
quietly accumulating stars?", you want a local copy with history.  repo-radar
keeps two tables: a current-state table (one row per repo, upserted on every
sync) and an append-only snapshot history (one row per repo per sync), so
deltas are a one-line query later.

Stdlib only — no `requests`, no `SQLAlchemy`, no API key required for public
repos (though `GH_TOKEN` raises the rate limit from 60 to 5,000 req/hr).

## Install

```bash
git clone https://github.com/SkimMilkSwag/repo-radar
cd repo-radar
pip install -e .        # puts `repo-radar` on your PATH
```

Or skip the install and run from source: `python -m reporadar.main <cmd>`.

## Usage

```bash
# Snapshot an org's public repos into ./repo_radar.db
export GH_TOKEN=ghp_...          # optional; raises rate limits
repo-radar sync SkimMilkSwag
# synced 9 repo(s) for SkimMilkSwag: 142 stars, 31 forks (Python:7, Go:1, None:1)

# Most-starred tracked repos
repo-radar top 5

# How has one repo's star count moved across your snapshots?
repo-radar history SkimMilkSwag/repo-radar
# 2026-09-17T03:12:44Z  stars 0       +0  forks 0      +0

# Annotate a sync (e.g. after a big refactor) and see the label in history:
repo-radar sync SkimMilkSwag --note post-rewrite
repo-radar history SkimMilkSwag/repo-radar
# ...  stars 0       +0  forks 0      +0  [post-rewrite]
```

`history` prints newest-first and shows `+N`/`-N` deltas vs the previous
snapshot — the first snapshot has no delta by definition. A sync's optional
`--note TEXT` is stamped onto that run's history rows and printed next to the
matching line, so an annotated snapshot stays identifiable months later (the
`--json` output carries it as a `note` field).

### Options

| Command | Flags | Notes |
|---------|-------|-------|
| `sync OWNER...` | `--db PATH`, `--private`, `--note TEXT`, `--quiet` | db defaults to `./repo_radar.db`; one or more owners per run, all merged into the same db; `--note` labels this run's snapshot for `history` output; `--quiet` drops the per-owner summary lines so an all-success run is silent (errors and exit code unchanged) — for cron |
| `top [N]` | `--db PATH`, `--json` | N defaults to 10; `--json` prints a JSON list of repos |
| `history REPO` | `--limit N`, `--since DAYS`, `--db PATH`, `--json` | N defaults to 20 snapshots; `--since` accepts fractional days (e.g. `1.5`) but clamps down to whole days — `1.5` behaves exactly like `1`; negative values clamp to "now" (empty window); `--json` prints snapshots with delta fields |
| `report` | `--db PATH`, `--since DAYS`, `--json` | markdown table: per-language totals + growth since the oldest snapshot (or within the last N days with `--since`; fractional values clamp down to whole days, same as `history`); `--json` prints the same data as a JSON document — per-language rows (`language`, `repos`, `stars`, `delta_stars`, `forks`, `delta_forks`; null delta when a language was added after the baseline) plus a total row |
| `search TERM` | `--limit N`, `--db PATH`, `--json` | full-text search over names + descriptions (SQLite FTS5; LIKE fallback on minimal builds); multi-word terms OR each word; most-starred first |
| `export [DB]` | `--csv PATH`, `--db PATH` | JSON on stdout, or CSV via `--csv` ('-' for stdout); the db is taken from the DB positional when given, else `--db`, else the default — an explicit `--db` wins over a positional when both are passed; exits 1 on an empty db |
| `prune OWNER...` | `--dry-run`, `--db PATH` | re-fetch the owners and drop tracked repos that are no longer on GitHub (deleted/renamed, i.e. 404 on re-fetch); history rows are kept; per-owner API errors abort before anything is removed |
| `snapshots` | `--db PATH`, `--json` | list stored snapshot times, newest first, with how many repos each covers and any `sync --note` label; the companion to `diff` for discovering which timestamps exist |
| `watch OWNER...` | `--db PATH`, `--json` | sync the owners' repos and print only those whose stars or forks changed since the previous snapshot; first-seen repos are listed as "new"; a quiet run (no changes) prints one line and exits 0 — for cron; `--json` emits old/new counts + per-field deltas |
| `top-gainers [N]` | `--since DAYS`, `--db PATH`, `--json` | rank tracked repos by stars gained since their first snapshot (or within the last N days with `--since`; fractional values clamp down, negatives warn and empty); new repos show their full current count as the gain; `--json` emits `{full_name, stars_now, stars_base, gained}` objects |
| `diff OLD NEW` | `--db PATH`, `--json` | compare two named snapshots (refs: `first`, `last`, 1-based index, or exact timestamp): repos added after OLD, removed before/at NEW, and star/fork movement of survivors; a no-change diff prints one line and exits 0; `--json` emits `{old, new, added, removed, moved}` |

## Using the db directly

The schema is deliberately boring — three tables, plain columns:

```sql
sqlite3 repo_radar.db

-- total stars per language, current state
SELECT COALESCE(language, '(none)') AS lang, SUM(stars)
FROM repos GROUP BY lang ORDER BY 2 DESC;

-- star growth of one repo between your snapshots
SELECT synced_at, stars,
       stars - LAG(stars) OVER (ORDER BY synced_at) AS delta
FROM history WHERE full_name = 'owner/name';

-- full-text search over names and descriptions
SELECT r.full_name, r.stars
FROM repo_search s JOIN repos r ON r.rowid = s.rowid
WHERE repo_search MATCH '"deploy" OR "ci"'
ORDER BY r.stars DESC;
```

Run `sync` on a schedule (cron, launchd, whatever) and the history table
fills in one row per repo per run.

## Library use

The CLI is thin over three importable modules:

```python
from reporadar.client import list_repos
from reporadar.normalize import normalize_repo, summarize
from reporadar.storage import connect, upsert_repos

repos = [normalize_repo(r) for r in list_repos("SkimMilkSwag")]
conn = connect("my.db")
upsert_repos(conn, repos)      # current state + history, one transaction
print(summarize(repos))
```

## Tests

Offline: the network layer is monkeypatched and every test uses a temp db.

```bash
python -m pytest tests/ -q
# 124 passed
```

## License

MIT — see [LICENSE](LICENSE).
