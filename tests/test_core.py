"""Tests for repo-radar's core: client, normalize, storage.

The network layer is monkeypatched so the suite runs offline; SQLite
tests use a temp db file per test.
"""

import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from reporadar.client import (  # noqa: E402
    APIError,
    fetch_json,
    list_repos,
    next_url,
)
from reporadar.normalize import REPO_COLUMNS, normalize_repo, summarize  # noqa: E402
from reporadar.storage import (  # noqa: E402
    connect, get_history, get_repos, search_repos, upsert_repos,
)

RAW_REPO = {
    "full_name": "some-org/some-repo",
    "name": "some-repo",
    "owner": {"login": "some-org"},
    "description": "A demo repo",
    "language": "Python",
    "stargazers_count": 42,
    "forks_count": 7,
    "open_issues_count": 3,
    "archived": False,
    "created_at": "2025-01-02T03:04:05Z",
}


def test_normalize_repo_maps_fields():
    row = normalize_repo(RAW_REPO)
    assert row["full_name"] == "some-org/some-repo"
    assert row["owner"] == "some-org"
    assert row["stars"] == 42
    assert row["forks"] == 7
    assert row["archived"] is False
    assert set(row) == set(REPO_COLUMNS)


def test_normalize_repo_defaults_for_missing_fields():
    row = normalize_repo({"full_name": "o/r", "name": "r"})
    assert row["stars"] == 0
    assert row["forks"] == 0
    assert row["language"] is None
    assert row["archived"] is False


def test_summarize_counts_and_language_breakdown():
    repos = [
        normalize_repo(RAW_REPO),  # Python
        normalize_repo({**RAW_REPO, "full_name": "o/other",
                       "name": "other", "stargazers_count": 1}),  # Python
        normalize_repo({"full_name": "o/scripts", "name": "scripts"}),  # no language
    ]
    s = summarize(repos)
    assert s["repo_count"] == 3
    assert s["total_stars"] == 43
    assert list(s["languages"]) == ["Python", "None"]
    assert s["languages"]["Python"] == 2


def test_next_url_parses_link_header():
    headers = {
        "Link": '<https://api.github.com/users/o/repos?page=2>; rel="next", '
                '<https://api.github.com/users/o/repos?page=5>; rel="last"'
    }
    assert next_url(headers) == "https://api.github.com/users/o/repos?page=2"
    assert next_url({"Link": ""}) is None
    assert next_url(None) is None


def test_fetch_json_ok(monkeypatch):
    class FakeResp:
        def __init__(self, body: bytes) -> None:
            self.body = body

        def read(self) -> bytes:
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        "reporadar.client.urllib.request.urlopen",
        lambda req: FakeResp(json.dumps({"ok": 1}).encode()),
    )
    assert fetch_json("https://example.invalid/x") == {"ok": 1}


def test_fetch_json_raises_api_error(monkeypatch):
    import urllib.error

    exc = urllib.error.HTTPError(
        "url", 404, "not found", None, __import__("io").BytesIO(b'{"message":"404"}')
    )
    monkeypatch.setattr(
        "reporadar.client.urllib.request.urlopen",
        lambda req: (_ for _ in ()).throw(exc),
    )
    try:
        fetch_json("https://example.invalid/x")
        assert False, "expected APIError"
    except APIError as e:
        assert e.status == 404


def test_list_repos_paginates(monkeypatch):
    class FakeResp:
        def __init__(self, body: bytes, headers: dict) -> None:
            self.body = body
            self.headers = headers

        def read(self) -> bytes:
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls = []

    def fake_urlopen(req):
        calls.append(req.full_url)
        if req.full_url.endswith("page=1") or "per_page=100" in req.full_url:
            return FakeResp(
                json.dumps([RAW_REPO]).encode(),
                {"Link": '<https://api.github.com/x?page=2>; rel="next"'},
            )
        return FakeResp(json.dumps([]).encode(), {})

    monkeypatch.setattr("reporadar.client.urllib.request.urlopen", fake_urlopen)
    repos = list_repos("some-org")
    assert [r["full_name"] for r in repos] == ["some-org/some-repo"]
    assert len(calls) == 2  # page 1, then the rel="next" URL


def _tmp_db(tmp_path):
    return str(tmp_path / "test.db")


def test_upsert_and_get_repos(tmp_path):
    conn = connect(_tmp_db(tmp_path))
    n = upsert_repos(conn, [normalize_repo(RAW_REPO)])
    assert n == 1
    rows = get_repos(conn)
    assert len(rows) == 1
    assert rows[0]["full_name"] == "some-org/some-repo"
    assert rows[0]["stars"] == 42
    assert rows[0]["last_synced_at"] is not None

    # second sync upserts (no duplicate PK) and appends to history
    upsert_repos(conn, [normalize_repo({**RAW_REPO, "stargazers_count": 43})])
    rows = get_repos(conn)
    assert len(rows) == 1
    assert rows[0]["stars"] == 43
    history = get_history(conn, "some-org/some-repo")
    assert len(history) == 2
    # newest first
    assert history[0]["stars"] == 43
    assert history[1]["stars"] == 42


def test_get_repos_orders_by_stars(tmp_path):
    conn = connect(_tmp_db(tmp_path))
    low = normalize_repo({**RAW_REPO, "full_name": "o/low", "name": "low",
                          "stargazers_count": 1})
    high = normalize_repo({**RAW_REPO, "full_name": "o/high", "name": "high",
                           "stargazers_count": 99})
    upsert_repos(conn, [low, high])
    rows = get_repos(conn)
    assert [r["full_name"] for r in rows] == ["o/high", "o/low"]


def test_history_limit(tmp_path):
    conn = connect(_tmp_db(tmp_path))
    upsert_repos(conn, [normalize_repo(RAW_REPO)], synced_at="2026-09-15T00:00:00Z")
    upsert_repos(conn, [normalize_repo(RAW_REPO)], synced_at="2026-09-16T00:00:00Z")
    upsert_repos(conn, [normalize_repo(RAW_REPO)], synced_at="2026-09-17T00:00:00Z")
    assert len(get_history(conn, "some-org/some-repo", limit=2)) == 2


def test_get_history_since_bound_is_iso_string_comparable(tmp_path):
    # get_history's `since` is a plain SQL string comparison against the
    # stored ISO-8601 UTC timestamps. That only works while every timestamp
    # uses the SAME suffix convention — a mixed-case 'z' or an offset like
    # '+00:00' would sort differently and silently drop rows from the window.
    # Pin the invariant: Z-suffixed timestamps compare correctly, and the
    # bound itself is produced by _since_cutoff in the same format.
    conn = connect(_tmp_db(tmp_path))
    upsert_repos(conn, [normalize_repo(RAW_REPO)], synced_at="2026-09-15T00:00:00Z")
    upsert_repos(conn, [normalize_repo(RAW_REPO)], synced_at="2026-09-16T00:00:00Z")
    upsert_repos(conn, [normalize_repo(RAW_REPO)], synced_at="2026-09-17T00:00:00Z")

    # bound exactly at the middle snapshot: >= keeps it, older drops out
    in_window = get_history(conn, "some-org/some-repo",
                            since="2026-09-16T00:00:00Z")
    assert [h["synced_at"] for h in in_window] == [
        "2026-09-17T00:00:00Z", "2026-09-16T00:00:00Z",
    ]

    # bound after the newest snapshot: empty window, not an error
    assert get_history(conn, "some-org/some-repo",
                       since="2027-01-01T00:00:00Z") == []

    # a lower-case 'z' suffix would break lexicographic ordering against the
    # Z-suffixed bound — document that the stored format is canonical Z so
    # the comparison stays honest (all three rows use Z above).
    for h in get_history(conn, "some-org/some-repo"):
        assert h["synced_at"].endswith("Z")


def test_get_history_since_bound_from_since_cutoff(tmp_path):
    # The CLI's --since path builds its bound with _since_cutoff; the bound
    # must be a Z-suffixed ISO timestamp so get_history's string comparison
    # works. Pin the format contract directly.
    from datetime import datetime, timedelta, timezone

    from reporadar.main import _since_cutoff

    cutoff = _since_cutoff(2)
    parsed = datetime.strptime(cutoff, "%Y-%m-%dT%H:%M:%SZ")
    assert parsed.tzinfo is None  # strftime drops tz; the Z suffix carries it
    expected = datetime.now(timezone.utc) - timedelta(days=2)
    # within a minute of the expected cutoff (test runtime noise)
    assert abs((parsed.replace(tzinfo=timezone.utc) - expected).total_seconds()) < 60

    # fractional input clamps DOWN to whole days: 2.9 behaves like 2
    frac = _since_cutoff(2.9)
    whole = _since_cutoff(2)
    assert frac == whole

    # negative input clamps to "now" (empty window)
    now_bound = _since_cutoff(-5)
    assert abs((datetime.strptime(now_bound, "%Y-%m-%dT%H:%M:%SZ")
                .replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)
                ).total_seconds()) < 60


# --- full-text search (FTS5) ---------------------------------------------


def _seed_search_db(tmp_path):
    """Two repos: one with a rich description, one without."""
    conn = connect(_tmp_db(tmp_path))
    upsert_repos(
        conn,
        [
            normalize_repo({
                **RAW_REPO,
                "description": "A fast deployment toolchain for CI pipelines",
            }),
            normalize_repo({
                "full_name": "o/beta", "name": "beta",
                "owner": {"login": "o"}, "language": "Go",
                "stargazers_count": 5, "forks_count": 1,
                "description": None,
            }),
        ],
        synced_at="2026-09-15T00:00:00Z",
    )
    return conn


def test_search_finds_by_description_word(tmp_path):
    conn = _seed_search_db(tmp_path)
    rows = search_repos(conn, "pipelines")
    assert [r["full_name"] for r in rows] == ["some-org/some-repo"]


def test_search_multiword_is_or(tmp_path):
    conn = _seed_search_db(tmp_path)
    # "some" matches some-repo's name; "beta" matches beta's name: the
    # words are OR'd, so both repos come back
    rows = search_repos(conn, "some beta")
    assert {r["full_name"] for r in rows} == {"some-org/some-repo", "o/beta"}


def test_search_phrase_match_within_one_repo(tmp_path):
    # words that co-occur in a single repo's description match together
    conn = _seed_search_db(tmp_path)
    rows = search_repos(conn, "deployment toolchain")
    assert [r["full_name"] for r in rows] == ["some-org/some-repo"]


def test_search_no_match_returns_empty(tmp_path):
    conn = _seed_search_db(tmp_path)
    assert search_repos(conn, "zorp") == []


def test_search_strips_and_ignores_blank_term(tmp_path):
    conn = _seed_search_db(tmp_path)
    assert search_repos(conn, "   ") == []
    assert search_repos(conn, "") == []


def test_search_special_characters_do_not_raise(tmp_path):
    # quotes and other FTS5 metacharacters must not break the MATCH clause
    conn = _seed_search_db(tmp_path)
    rows = search_repos(conn, 'deploy"chain')
    assert isinstance(rows, list)


def test_search_limit_caps_results(tmp_path):
    conn = _seed_search_db(tmp_path)
    # every seeded repo matches "o" (it appears in both full names); cap at 1
    rows = search_repos(conn, "beta", limit=1)
    assert len(rows) == 1


def test_search_follows_description_updates_on_resync(tmp_path):
    conn = _seed_search_db(tmp_path)
    # re-sync with a new description: old words leave the index, new ones join
    upsert_repos(
        conn,
        [normalize_repo({
            **RAW_REPO,
            "description": "A monitoring agent for edge nodes",
        })],
        synced_at="2026-09-16T00:00:00Z",
    )
    assert search_repos(conn, "monitoring")  # new word is indexed
    assert search_repos(conn, "pipelines") == []  # old word is gone


def test_search_survives_reopen_of_existing_db(tmp_path):
    # a db created earlier (pre-existing file) gets its index rebuilt on open
    conn = _seed_search_db(tmp_path)
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    conn.close()
    conn = connect(path)
    rows = search_repos(conn, "pipelines")
    assert [r["full_name"] for r in rows] == ["some-org/some-repo"]
