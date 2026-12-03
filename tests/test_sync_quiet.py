"""Tests for ``sync --quiet`` (silent runs for cron jobs).

All offline via monkeypatch of ``list_repos``: deterministic raw payloads,
throwaway db in a temp dir.  Pins the contract that quiet suppresses only
the per-owner success line — errors and exit codes behave exactly like a
non-quiet run.
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from reporadar import main as cli  # noqa: E402


def _raw(name: str, owner: str = "org", stars: int = 0, forks: int = 0):
    return {
        "full_name": f"{owner}/{name}",
        "name": name,
        "owner": {"login": owner},
        "description": None,
        "language": "Python",
        "stargazers_count": stars,
        "forks_count": forks,
        "open_issues_count": 0,
        "archived": False,
        "created_at": "2025-06-01T00:00:00Z",
    }


def test_sync_quiet_success_is_silent_and_exit_0(tmp_path, monkeypatch, capsys):
    db = str(tmp_path / "q.db")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "reporadar.main.list_repos",
        lambda owner, token=None, include_private=False: [_raw("alpha", stars=10)],
    )
    rc = cli.main(["sync", "org", "--db", db, "--quiet"])
    out = capsys.readouterr().out
    assert rc == 0
    # the summary line that a plain sync prints is gone entirely
    assert out == ""

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT full_name, stars FROM repos").fetchall()
    conn.close()
    # quiet changes the output, not the behaviour: the db was written
    assert len(rows) == 1
    assert rows[0]["full_name"] == "org/alpha"
    assert rows[0]["stars"] == 10


def test_sync_quiet_partial_failure_still_reports_and_exits_1(
    tmp_path, monkeypatch, capsys
):
    """One good owner, one 404: the error line survives; exit code is 1."""
    db = str(tmp_path / "q.db")
    monkeypatch.chdir(tmp_path)

    def fake(owner, token=None, include_private=False):
        if owner == "good":
            return [_raw("alpha", owner="good", stars=3)]
        raise cli.APIError(404, "Not Found")

    monkeypatch.setattr("reporadar.main.list_repos", fake)
    rc = cli.main(["sync", "good", "bad-owner", "--db", db, "--quiet"])
    # readouterr() grabs both streams in one call; calling it twice would
    # empty the second capture
    captured = capsys.readouterr()
    out, err = captured.out, captured.err
    assert rc == 1
    # the failing owner is still reported on stderr...
    assert "error: bad-owner" in err
    # ...and the successful owner stays silent
    assert out == ""

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT full_name FROM repos").fetchall()
    conn.close()
    # the good owner's fetch was upserted despite its sibling failing
    assert [r["full_name"] for r in rows] == ["good/alpha"]


def test_sync_quiet_flag_off_by_default(tmp_path, monkeypatch, capsys):
    """Without --quiet the per-owner summary line still prints."""
    db = str(tmp_path / "q.db")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "reporadar.main.list_repos",
        lambda owner, token=None, include_private=False: [_raw("alpha", stars=5)],
    )
    rc = cli.main(["sync", "org", "--db", db])
    out = capsys.readouterr().out
    assert rc == 0
    assert "synced 1 repo(s) for org" in out


def test_cli_parser_has_quiet_flag():
    """The sync subcommand exposes --quiet (argparse wiring)."""
    parser = cli.build_parser()
    args = parser.parse_args(["sync", "org", "--quiet"])
    assert args.quiet is True
    # and it's off by default, like every other opt-in flag
    args2 = parser.parse_args(["sync", "org"])
    assert args2.quiet is False


def test_sync_quiet_multi_owner_prints_one_line_per_non_quiet(
    tmp_path, monkeypatch, capsys
):
    """Quiet suppresses every owner's line, not just the first."""
    db = str(tmp_path / "q.db")
    monkeypatch.chdir(tmp_path)

    def fake(owner, token=None, include_private=False):
        return [_raw("alpha", owner=owner, stars=1)]

    monkeypatch.setattr("reporadar.main.list_repos", fake)

    rc = cli.main(["sync", "one", "two", "three", "--db", db])
    out = capsys.readouterr().out
    assert rc == 0
    # the baseline: one summary line per owner
    assert len(out.splitlines()) == 3

    rc = cli.main(["sync", "one", "two", "three", "--db", db, "--quiet"])
    out2 = capsys.readouterr().out
    assert rc == 0
    assert out2 == ""


def test_sync_quiet_still_stamps_note(tmp_path, monkeypatch, capsys):
    """--quiet changes output only; --note still lands on the history row."""
    db = str(tmp_path / "q.db")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "reporadar.main.list_repos",
        lambda owner, token=None, include_private=False: [_raw("alpha", stars=10)],
    )
    rc = cli.main(["sync", "org", "--db", db, "--note", "v2", "--quiet"])
    assert rc == 0
    assert capsys.readouterr().out == ""

    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    note = conn.execute("SELECT note FROM history LIMIT 1").fetchone()["note"]
    conn.close()
    assert note == "v2"
