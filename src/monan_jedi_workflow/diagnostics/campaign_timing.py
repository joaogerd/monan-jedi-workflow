"""Export elapsed workflow times from simpleWorkflow's durable history."""

import argparse
from contextlib import closing
import csv
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import sys

_TASK_NAME = re.compile(r"(init\d+|c\d+)_(.+)_([^_]+)")


def _interval(start, end):
    if not start or not end:
        return None
    begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
    finish = datetime.fromisoformat(end.replace("Z", "+00:00"))
    if begin.utcoffset() is None or finish.utcoffset() is None or finish < begin:
        raise ValueError(f"Invalid workflow interval: {start} to {end}")
    return begin, finish


def _seconds(interval):
    return (interval[1] - interval[0]).total_seconds() if interval else None


def _write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def export_timing(case: Path, output: Path) -> dict:
    database = case / ".simpleworkflow" / "state.sqlite3"
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("BEGIN")
        runs = connection.execute(
            "SELECT created_at, finished_at FROM run_history ORDER BY created_at"
        ).fetchall()
        attempts = connection.execute(
            """SELECT run_id, cycle_id, task, attempt, status, started_at, finished_at
               FROM attempt_history ORDER BY started_at, run_id, task, attempt"""
        ).fetchall()

    windows = [interval for start, end in runs if (interval := _interval(start, end))]
    rows = []
    stages = {}
    for run, cycle, task, attempt, status, start, finish in attempts:
        match = _TASK_NAME.fullmatch(task)
        if match:
            group, stage, action = match.groups()
            phase = "initialization" if group.startswith("init") else "cycling"
        else:
            phase, group, stage, action = "other", "", task, ""
        duration = _seconds(_interval(start, finish))
        rows.append(dict(run_id=run, cycle_id=cycle, task_group=group, phase=phase,
                         stage=stage, action=action, task=task, attempt=attempt,
                         status=status, started_at=start, finished_at=finish,
                         elapsed_seconds=duration))
        for category in ("all", action) if action else ("all",):
            key = (phase, stage, category)
            aggregate = stages.setdefault(key, dict(phase=phase, stage=stage, action=category,
                                                    attempts=0, timed_attempts=0,
                                                    elapsed_seconds=None))
            aggregate["attempts"] += 1
            if duration is not None:
                aggregate["timed_attempts"] += 1
                aggregate["elapsed_seconds"] = (aggregate["elapsed_seconds"] or 0) + duration

    workflow_span = (min(window[0] for window in windows),
                     max(window[1] for window in windows)) if windows else None
    report = {
        "database": str(database.resolve()),
        "recorded_runs": len(runs),
        "runs_with_timing": len(windows),
        "wall_elapsed_seconds": _seconds(workflow_span),
        "summed_run_seconds": sum(map(_seconds, windows)) if windows else None,
        "recorded_attempts": len(rows),
        "attempts_with_timing": sum(row["elapsed_seconds"] is not None for row in rows),
    }
    output.mkdir(parents=True, exist_ok=True)
    _write_csv(output / "task_timing.csv",
               ("run_id", "cycle_id", "task_group", "phase", "stage", "action", "task",
                "attempt", "status", "started_at", "finished_at", "elapsed_seconds"), rows)
    _write_csv(output / "stage_timing.csv",
               ("phase", "stage", "action", "attempts", "timed_attempts", "elapsed_seconds"),
               [stages[key] for key in sorted(stages)])
    (output / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="experiment timing")
    parser.add_argument("case", nargs="?", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path)
    options = parser.parse_args(argv)
    output = options.output or options.case / "diagnostics" / "timing"
    try:
        report = export_timing(options.case, output)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"[ERRO] Histórico de tempos indisponível: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    print(f"Relatório: {output.resolve()}")
    return 0
