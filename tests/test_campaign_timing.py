import csv
import json
import sqlite3

from monan_jedi_workflow.cli.unified_cli import _experiment


def test_timing_keeps_retries_and_gaps_separate(tmp_path):
    state = tmp_path / ".simpleworkflow"
    state.mkdir()
    database = state / "state.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.executescript("""
        CREATE TABLE run_history (created_at TEXT, finished_at TEXT);
        CREATE TABLE attempt_history (
            run_id TEXT, cycle_id TEXT, task TEXT, attempt INT, status TEXT,
            started_at TEXT, finished_at TEXT
        );
        INSERT INTO run_history VALUES
            ('2026-01-30T00:00:00Z', '2026-01-30T00:03:00Z'),
            ('2026-01-30T00:05:00Z', '2026-01-30T00:07:00Z'),
            ('2026-01-30T00:08:00Z', NULL);
        INSERT INTO attempt_history VALUES
            ('a', '', 'init000_wps_run', 1, 'success',
             '2026-01-30T00:00:10Z', '2026-01-30T00:01:00Z'),
            ('a', '', 'c00000_jedi_run', 1, 'failed',
             '2026-01-30T00:01:00Z', '2026-01-30T00:03:00Z'),
            ('b', '', 'c00000_jedi_run', 2, 'success',
             '2026-01-30T00:05:00Z', '2026-01-30T00:06:30Z'),
            ('b', '', 'c00000_jedi_validate', 1, 'success',
             '2026-01-30T00:06:30Z', '2026-01-30T00:07:00Z'),
            ('c', '', 'c00001_jedi_run', 1, 'running',
             '2026-01-30T00:08:00Z', NULL);
        """)

    assert _experiment(["timing", str(tmp_path)]) == 0
    output = tmp_path / "diagnostics" / "timing"
    report = json.loads((output / "summary.json").read_text())
    assert report["wall_elapsed_seconds"] == 420
    assert report["summed_run_seconds"] == 300
    assert report["runs_with_timing"] == 2
    assert report["attempts_with_timing"] == 4
    with (output / "stage_timing.csv").open() as stream:
        stages = {(row["phase"], row["stage"], row["action"]): row
                  for row in csv.DictReader(stream)}
    assert float(stages["initialization", "wps", "all"]["elapsed_seconds"]) == 50
    assert float(stages["cycling", "jedi", "all"]["elapsed_seconds"]) == 240
    assert float(stages["cycling", "jedi", "run"]["elapsed_seconds"]) == 210
    with (output / "task_timing.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert [row["status"] for row in rows if row["task"] == "c00000_jedi_run"] == [
        "failed", "success",
    ]
    assert rows[-1]["elapsed_seconds"] == ""


def test_missing_history_does_not_create_database(tmp_path):
    assert _experiment(["timing", str(tmp_path)]) == 2
    assert list(tmp_path.iterdir()) == []
