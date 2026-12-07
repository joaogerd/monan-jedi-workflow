"""Cycle-aware MPAS forecast preparation, PBS execution and validation."""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from monan_jedi_workflow.experiments.cycle_context import CycleContext, parse_cycle_time
from monan_jedi_workflow.validation.netcdf_validation import NetcdfStructureContract, validate_netcdf_structure
from monan_jedi_workflow.execution.pbs_directives import pbs_header_lines, pbs_runtime_library_lines, pbs_linker_preflight_lines
from monan_jedi_workflow.environment.scientific_environment import render_native_site_setup
from monan_jedi_workflow.execution.scheduler import PBSError, query
from monan_jedi_workflow.configuration.stage_config import (
    StageConfigurationError,
    cycle_render_context,
    load_stage_config,
    render_declared_variables,
    render_text,
    resolve_path,
)

_STAGE_DIR = ".monan-jedi-workflow"
_MANIFEST_NAME = "mpas-submission.json"
_DEFAULT_LOG_PATTERNS = (
    "stdout.log",
    "stderr.log",
    "log.atmosphere.*.out",
    "log.atmosphere.*.err",
)


class MPASValidationError(RuntimeError):
    """MPAS execution did not satisfy its declared run contract."""


@dataclass(frozen=True)
class MPASRun:
    """Resolved filesystem layout for a single cycle-specific MPAS run."""

    cycle: CycleContext
    run_dir: Path
    pbs_path: Path
    manifest_path: Path
    config_dir: Path
    config: dict[str, Any]
    context: dict[str, str]


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _require_mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StageConfigurationError(f"{label} must be a mapping.")
    return value


def _require_list(value: Any, label: str, *, non_empty: bool = False) -> list[Any]:
    if not isinstance(value, list):
        raise StageConfigurationError(f"{label} must be a list.")
    if non_empty and not value:
        raise StageConfigurationError(f"{label} cannot be empty.")
    return value


def _safe_link(source: Path, target: Path) -> None:
    if not source.exists():
        raise FileNotFoundError(f"MPAS stage source does not exist: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        if target.is_symlink() and target.resolve() == source.resolve():
            return
        if target.is_symlink():
            target.unlink()
        else:
            raise FileExistsError(
                "MPAS stage refuses to overwrite a non-link target: " f"{target}"
            )
    target.symlink_to(source)


def _render_template(source: Path, target: Path, context: dict[str, str]) -> None:
    if not source.is_file():
        raise FileNotFoundError(f"MPAS template does not exist: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        content = source.read_text(encoding="utf-8").format(**context)
    except KeyError as error:
        raise StageConfigurationError(
            f"MPAS template {source} uses an unknown placeholder: {error.args[0]!r}"
        ) from error
    target.write_text(content, encoding="utf-8")


def _clean_declared_outputs(run_dir: Path, patterns: list[Any]) -> None:
    for item in patterns:
        if not isinstance(item, str) or not item:
            raise StageConfigurationError("mpas.clean_patterns must contain non-empty strings.")
        for path in run_dir.glob(item):
            if path.is_file() or path.is_symlink():
                path.unlink()


def _archive_previous_logs(run: MPASRun) -> Path | None:
    """Move logs from an earlier execution out of the active runtime.

    This runs only immediately before a real qsub. Scientific products are
    deliberately outside the supported patterns and are never removed here.
    """
    raw_patterns = run.config.get("log_patterns", list(_DEFAULT_LOG_PATTERNS))
    patterns = _require_list(raw_patterns, "mpas.log_patterns")
    if any(not isinstance(item, str) or not item for item in patterns):
        raise StageConfigurationError("mpas.log_patterns must contain non-empty strings.")
    logs = sorted(
        {
            path
            for pattern in patterns
            for path in run.run_dir.glob(pattern)
            if path.is_file() or path.is_symlink()
        }
    )
    if not logs:
        return None

    archive_root = run.run_dir / _STAGE_DIR / "previous-logs"
    archive = archive_root / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = 1
    while archive.exists():
        archive = archive_root / f"{archive.name}-{suffix}"
        suffix += 1
    archive.mkdir(parents=True)
    for path in logs:
        shutil.move(str(path), archive / path.name)
    return archive


def load_mpas_run(config_dir: Path, cycle_time: str) -> MPASRun:
    """Load ``mpas.yaml`` and resolve a concrete execution layout for one cycle."""
    config_dir = config_dir.resolve()
    config = load_stage_config(config_dir, "mpas.yaml", "mpas")
    cycle = parse_cycle_time(cycle_time)
    lead_hours = int(config.get("lead_hours", 0))
    if lead_hours < 0:
        raise StageConfigurationError("mpas.lead_hours must not be negative.")
    context = cycle_render_context(cycle, lead_hours=lead_hours)
    contract = _require_mapping(config.get("forecast_contract", {}), "mpas.forecast_contract")
    interval = 0
    if contract:
        try:
            run_hours = int(contract.get("run_hours"))
            interval = int(contract.get("da_state_interval_hours"))
            mpi_ranks = int(contract.get("mpi_ranks"))
        except (TypeError, ValueError) as error:
            raise StageConfigurationError(
                "MPAS forecast_contract run_hours, da_state_interval_hours and "
                "mpi_ranks must be integers"
            ) from error
        if run_hours != lead_hours:
            raise StageConfigurationError(
                "mpas.forecast_contract.run_hours must match mpas.lead_hours"
            )
        if interval <= 0 or lead_hours <= 0 or lead_hours % interval:
            raise StageConfigurationError(
                "mpas.forecast_contract.da_state_interval_hours must be positive "
                "and divide mpas.lead_hours"
            )
        if mpi_ranks <= 0:
            raise StageConfigurationError(
                "mpas.forecast_contract.mpi_ranks must be positive"
            )
        partition = contract.get("partition")
        if not isinstance(partition, str) or not partition:
            raise StageConfigurationError(
                "mpas.forecast_contract.partition must be a non-empty string"
            )
        for key in ("do_restart", "do_DAcycling"):
            if not isinstance(contract.get(key), bool):
                raise StageConfigurationError(
                    f"mpas.forecast_contract.{key} must be boolean"
                )
        if "IAU" not in contract:
            raise StageConfigurationError("mpas.forecast_contract must declare IAU")

    intermediate_hours = interval if interval else lead_hours
    intermediate = cycle.value + timedelta(hours=intermediate_hours)
    context = {
        **context,
        "mpas_da_state_file_time": intermediate.strftime("%Y-%m-%d_%H.%M.%S"),
        "mpas_da_state_time": intermediate.strftime("%Y-%m-%d_%H:%M:%S"),
        # Backward-compatible aliases for existing six-hour FGAT case templates.
        "mpas_t_plus_3_file_time": intermediate.strftime("%Y-%m-%d_%H.%M.%S"),
        "mpas_t_plus_3_time": intermediate.strftime("%Y-%m-%d_%H:%M:%S"),
    }
    context = render_declared_variables(config, context, label="mpas")

    run_dir_value = config.get("run_dir")
    if not isinstance(run_dir_value, str) or not run_dir_value:
        raise StageConfigurationError("mpas.run_dir must be a non-empty string.")
    run_dir = resolve_path(
        run_dir_value,
        config_dir=config_dir,
        context=context,
        label="mpas.run_dir",
    )
    context = {**context, "run_dir": str(run_dir)}

    pbs = _require_mapping(config.get("pbs"), "mpas.pbs")
    if contract and int(pbs.get("mpiprocs", pbs.get("ncpus", 1))) != int(contract["mpi_ranks"]):
        raise StageConfigurationError(
            "mpas.pbs.mpiprocs must match mpas.forecast_contract.mpi_ranks."
        )
    pbs_name = pbs.get("filename", "run_mpas.pbs")
    pbs_path = run_dir / render_text(pbs_name, context, label="mpas.pbs.filename")
    return MPASRun(
        cycle=cycle,
        run_dir=run_dir,
        pbs_path=pbs_path,
        manifest_path=run_dir / _STAGE_DIR / _MANIFEST_NAME,
        config_dir=config_dir,
        config=config,
        context=context,
    )


def _render_pbs(run: MPASRun) -> None:
    pbs = _require_mapping(run.config.get("pbs"), "mpas.pbs")
    queue = render_text(pbs.get("queue"), run.context, label="mpas.pbs.queue")
    walltime = render_text(pbs.get("walltime"), run.context, label="mpas.pbs.walltime")
    select = int(pbs.get("select", 1))
    ncpus = int(pbs.get("ncpus", pbs.get("mpiprocs", 1)))
    mpiprocs = int(pbs.get("mpiprocs", ncpus))
    launcher = render_text(pbs.get("launcher", "mpiexec"), run.context, label="mpas.pbs.launcher")
    command = _require_list(pbs.get("command"), "mpas.pbs.command", non_empty=True)
    if any(not isinstance(item, str) or not item for item in command):
        raise StageConfigurationError("mpas.pbs.command must contain non-empty strings.")

    environment = _require_mapping(pbs.get("environment", {}), "mpas.pbs.environment")
    exports: list[str] = []
    for name, value in environment.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise StageConfigurationError("mpas.pbs.environment must map strings to strings.")
        exports.append(
            f"export {name}={shlex.quote(render_text(value, run.context, label=f'mpas.pbs.environment.{name}'))}"
        )
    bootstrap = _require_list(pbs.get("bootstrap", []), "mpas.pbs.bootstrap")
    if any(not isinstance(item, str) or not item for item in bootstrap):
        raise StageConfigurationError("mpas.pbs.bootstrap must contain non-empty shell commands.")
    bootstrap_lines = [
        render_text(item, run.context, label="mpas.pbs.bootstrap item")
        for item in bootstrap
    ]

    setup = _require_list(pbs.get("setup", []), "mpas.pbs.setup")
    if any(not isinstance(item, str) or not item for item in setup):
        raise StageConfigurationError("mpas.pbs.setup must contain non-empty script paths.")
    setup_lines = [
        "source " + shlex.quote(render_text(item, run.context, label="mpas.pbs.setup item"))
        for item in setup
    ]

    job_name = render_text(
        pbs.get("job_name", "mpas_{cycle_id}"), run.context, label="mpas.pbs.job_name"
    )
    stdout = render_text(pbs.get("stdout", "stdout.log"), run.context, label="mpas.pbs.stdout")
    stderr = render_text(pbs.get("stderr", "stderr.log"), run.context, label="mpas.pbs.stderr")
    rendered_command = shlex.join(
        [render_text(item, run.context, label="mpas.pbs.command item") for item in command]
    )

    run.pbs_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        *pbs_header_lines(
            job_name=job_name,
            queue=queue,
            select=select,
            ncpus=ncpus,
            mpiprocs=mpiprocs,
            walltime=walltime,
        ),
        "#PBS -j oe",
        "",
        "set -euo pipefail",
        f"cd {shlex.quote(str(run.run_dir))}",
        *render_native_site_setup(pbs, config_dir=run.config_dir),
        *bootstrap_lines,
        *setup_lines,
        *exports,
        *(pbs_runtime_library_lines() if not pbs.get("site_config") else []),
        "ulimit -s unlimited || true",
        *pbs_linker_preflight_lines(render_text(command[0], run.context, label="pbs.command executable")),
        f"{shlex.quote(launcher)} -n {mpiprocs} {rendered_command} > {shlex.quote(stdout)} 2> {shlex.quote(stderr)}",
        "",
    ]
    run.pbs_path.write_text("\n".join(lines), encoding="utf-8")
    run.pbs_path.chmod(0o755)


def prepare_mpas(config_dir: Path, cycle_time: str) -> MPASRun:
    """Stage links and templates, then render a PBS script for one MPAS cycle."""
    run = load_mpas_run(config_dir, cycle_time)
    run.run_dir.mkdir(parents=True, exist_ok=True)
    _clean_declared_outputs(run.run_dir, run.config.get("clean_patterns", []))

    for index, value in enumerate(
        _require_list(run.config.get("link_directories", []), "mpas.link_directories")
    ):
        if isinstance(value, dict):
            directory = _require_mapping(value, f"mpas.link_directories[{index}]")
            source_value = directory.get("source")
            include = _require_list(
                directory.get("include", []),
                f"mpas.link_directories[{index}].include",
                non_empty=True,
            )
            if any(not isinstance(name, str) or not name or Path(name).name != name for name in include):
                raise StageConfigurationError(
                    f"mpas.link_directories[{index}].include must contain plain filenames."
                )
        else:
            source_value = value
            include = None
        source_dir = resolve_path(
            source_value,
            config_dir=run.config_dir,
            context=run.context,
            label=f"mpas.link_directories[{index}]",
        )
        if not source_dir.is_dir():
            raise FileNotFoundError(f"MPAS asset directory does not exist: {source_dir}")
        sources = (source_dir / name for name in include) if include is not None else source_dir.iterdir()
        for source in sorted(sources):
            if source.is_file():
                _safe_link(source, run.run_dir / source.name)
            elif include is not None:
                raise FileNotFoundError(f"MPAS declared runtime asset does not exist: {source}")

    for index, raw_entry in enumerate(_require_list(run.config.get("links", []), "mpas.links")):
        entry = _require_mapping(raw_entry, f"mpas.links[{index}]")
        source = resolve_path(
            entry.get("source"),
            config_dir=run.config_dir,
            context=run.context,
            label=f"mpas.links[{index}].source",
        )
        target_text = render_text(entry.get("target"), run.context, label=f"mpas.links[{index}].target")
        target = Path(target_text)
        _safe_link(source, target if target.is_absolute() else run.run_dir / target)

    for index, raw_entry in enumerate(_require_list(run.config.get("templates", []), "mpas.templates")):
        entry = _require_mapping(raw_entry, f"mpas.templates[{index}]")
        source = resolve_path(
            entry.get("source"),
            config_dir=run.config_dir,
            context=run.context,
            label=f"mpas.templates[{index}].source",
        )
        target_text = render_text(entry.get("target"), run.context, label=f"mpas.templates[{index}].target")
        target = Path(target_text)
        _render_template(source, target if target.is_absolute() else run.run_dir / target, run.context)

    _render_pbs(run)
    _write_manifest(
        run,
        {
            "schema_version": 1,
            "prepared_at": _timestamp(),
            "cycle_time": run.cycle.cycle_time,
            "cycle_id": run.cycle.cycle_id,
            "run_dir": str(run.run_dir),
            "pbs_file": str(run.pbs_path),
            "state": "prepared",
        },
    )
    print(f"[OK] prepared MPAS cycle: {run.cycle.cycle_time}")
    return run


def _load_manifest(run: MPASRun) -> dict[str, Any]:
    if not run.manifest_path.exists():
        raise FileNotFoundError(
            "MPAS run manifest not found. Run 'mpas-prepare' first: " f"{run.manifest_path}"
        )
    try:
        value = json.loads(run.manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise PBSError(f"Invalid MPAS run manifest: {run.manifest_path}") from error
    if not isinstance(value, dict):
        raise PBSError(f"MPAS run manifest must be a JSON object: {run.manifest_path}")
    return value


def _write_manifest(run: MPASRun, value: dict[str, Any]) -> None:
    run.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = run.manifest_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(run.manifest_path)


def submit_mpas(
    config_dir: Path,
    cycle_time: str,
    *,
    resubmit: bool = False,
    wait: bool = False,
    poll_seconds: int = 30,
    timeout_seconds: int | None = None,
) -> str:
    """Submit a prepared MPAS cycle and optionally wait for its PBS job."""
    run = load_mpas_run(config_dir, cycle_time)
    manifest = _load_manifest(run)
    previous_job = manifest.get("job_id")
    if isinstance(previous_job, str) and previous_job and not resubmit:
        job_id = previous_job
        print(f"[SKIP] existing MPAS PBS submission: {job_id}")
    else:
        if not run.pbs_path.is_file():
            raise FileNotFoundError(f"MPAS PBS file not found: {run.pbs_path}")
        _archive_previous_logs(run)
        process = subprocess.run(
            ["qsub", str(run.pbs_path)],
            cwd=run.run_dir,
            text=True,
            capture_output=True,
            check=False,
        )
        if process.stdout.strip():
            print(process.stdout.strip())
        if process.stderr.strip():
            print(process.stderr.strip())
        if process.returncode != 0:
            raise PBSError(f"MPAS qsub failed with return code {process.returncode}")
        lines = [line.strip() for line in process.stdout.splitlines() if line.strip()]
        if not lines:
            raise PBSError("MPAS qsub returned no job identifier.")
        job_id = lines[-1].split()[0]
        manifest.update({"job_id": job_id, "submitted_at": _timestamp(), "state": "submitted"})
        _write_manifest(run, manifest)
        print(f"[OK] submitted MPAS PBS job: {job_id}")

    if wait:
        wait_mpas(config_dir, cycle_time, poll_seconds=poll_seconds, timeout_seconds=timeout_seconds)
    return job_id


def wait_mpas(
    config_dir: Path,
    cycle_time: str,
    *,
    poll_seconds: int = 30,
    timeout_seconds: int | None = None,
) -> str | None:
    """Wait for scheduler completion without declaring MPAS scientific success."""
    if poll_seconds < 1:
        raise ValueError("poll_seconds must be at least 1.")
    if timeout_seconds is not None and timeout_seconds < 1:
        raise ValueError("timeout_seconds must be at least 1 when provided.")
    run = load_mpas_run(config_dir, cycle_time)
    manifest = _load_manifest(run)
    job_id = manifest.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise PBSError("MPAS run manifest has no submitted job_id.")

    started = time.monotonic()
    last_state: str | None = None
    while True:
        present, state = query(job_id)
        elapsed = time.monotonic() - started
        if not present or state in {"C", "F"}:
            manifest.update(
                {
                    "state": "scheduler-finished",
                    "scheduler_last_state": state or last_state,
                    "scheduler_finished_at": _timestamp(),
                }
            )
            _write_manifest(run, manifest)
            print(f"[OK] MPAS scheduler finished: {job_id}")
            return state or last_state
        if timeout_seconds is not None and elapsed >= timeout_seconds:
            raise TimeoutError(f"Timed out after {timeout_seconds}s waiting for MPAS job {job_id}.")
        last_state = state
        print(f"[WAIT] MPAS job={job_id} state={state or 'unknown'} elapsed={int(elapsed)}s")
        time.sleep(poll_seconds)


def _netcdf_contract(raw: Any, run: MPASRun, label: str) -> tuple[Path, NetcdfStructureContract]:
    """Compile one declarative MPAS NetCDF validation entry."""
    value = _require_mapping(raw, label)
    path_value = value.get("path")
    if not isinstance(path_value, str) or not path_value:
        raise StageConfigurationError(f"{label}.path must be a non-empty string.")
    path_text = render_text(path_value, run.context, label=f"{label}.path")
    path = Path(path_text)
    path = path if path.is_absolute() else run.run_dir / path

    consumer = value.get("consumer", "next MONAN-JEDI workflow stage")
    if not isinstance(consumer, str) or not consumer:
        raise StageConfigurationError(f"{label}.consumer must be a non-empty string.")

    variables = _require_list(value.get("required_variables", []), f"{label}.required_variables")
    if any(not isinstance(item, str) or not item for item in variables):
        raise StageConfigurationError(f"{label}.required_variables must contain non-empty strings.")

    dimensions = _require_mapping(value.get("required_dimensions", {}), f"{label}.required_dimensions")
    for name, size in dimensions.items():
        if not isinstance(name, str) or not name or (size is not None and (not isinstance(size, int) or size < 1)):
            raise StageConfigurationError(f"{label}.required_dimensions must map names to positive integers or null.")

    attributes = _require_mapping(value.get("required_global_attributes", {}), f"{label}.required_global_attributes")
    for name, expected in attributes.items():
        if not isinstance(name, str) or not name or (expected is not None and not isinstance(expected, str)):
            raise StageConfigurationError(f"{label}.required_global_attributes must map names to strings or null.")

    time_variable = value.get("time_variable")
    if time_variable is not None and (not isinstance(time_variable, str) or not time_variable):
        raise StageConfigurationError(f"{label}.time_variable must be a non-empty string when set.")
    expected_time = value.get("expected_time")
    if expected_time is not None:
        if not isinstance(expected_time, str) or not expected_time:
            raise StageConfigurationError(f"{label}.expected_time must be a non-empty string when set.")
        expected_time = render_text(expected_time, run.context, label=f"{label}.expected_time")
        if time_variable is None:
            raise StageConfigurationError(f"{label}.expected_time requires time_variable.")

    return path, NetcdfStructureContract(
        consumer=consumer,
        required_variables=tuple(variables),
        required_dimensions=dimensions,
        required_global_attributes=attributes,
        time_variable=time_variable,
        expected_time=expected_time,
    )


def validate_mpas(config_dir: Path, cycle_time: str) -> Path:
    """Validate the MPAS log and products declared for one submitted cycle."""
    run = load_mpas_run(config_dir, cycle_time)
    manifest = _load_manifest(run)
    if manifest.get("worker_completed") is not True and (
        not isinstance(manifest.get("job_id"), str) or not manifest["job_id"]
    ):
        raise MPASValidationError("MPAS validation requires a submitted job manifest.")

    validation = _require_mapping(run.config.get("validation"), "mpas.validation")
    required_outputs = _require_list(
        validation.get("required_outputs"), "mpas.validation.required_outputs", non_empty=True
    )
    log_markers = _require_list(
        validation.get("required_log_markers"), "mpas.validation.required_log_markers", non_empty=True
    )
    if any(not isinstance(item, str) or not item for item in required_outputs + log_markers):
        raise StageConfigurationError(
            "mpas.validation outputs and markers must contain non-empty strings."
        )
    log_name = render_text(validation.get("log", "stdout.log"), run.context, label="mpas.validation.log")
    log_path = Path(log_name)
    log_path = log_path if log_path.is_absolute() else run.run_dir / log_path
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    missing_markers = [marker for marker in log_markers if marker not in log_text]

    missing_outputs: list[str] = []
    for value in required_outputs:
        path_text = render_text(value, run.context, label="mpas.validation.required_outputs item")
        path = Path(path_text)
        path = path if path.is_absolute() else run.run_dir / path
        if not path.is_file() or path.stat().st_size == 0:
            missing_outputs.append(value)

    netcdf_issues: list[str] = []
    netcdf_checks = _require_list(validation.get("netcdf", []), "mpas.validation.netcdf")
    for index, raw in enumerate(netcdf_checks):
        path, contract = _netcdf_contract(raw, run, f"mpas.validation.netcdf[{index}]")
        netcdf_issues.extend(validate_netcdf_structure(path, contract))

    report = {
        "schema_version": 1,
        "validated_at": _timestamp(),
        "cycle_time": run.cycle.cycle_time,
        "cycle_id": run.cycle.cycle_id,
        "job_id": manifest.get("job_id"),
        "valid": not missing_markers and not missing_outputs and not netcdf_issues,
        "log": str(log_path),
        "missing_log_markers": missing_markers,
        "missing_outputs": missing_outputs,
        "netcdf_issues": netcdf_issues,
    }
    report_path = run.manifest_path.with_name("mpas-validation.json")
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if not report["valid"]:
        details = []
        if missing_markers:
            details.append("missing log marker(s): " + ", ".join(missing_markers))
        if missing_outputs:
            details.append("missing output(s): " + ", ".join(missing_outputs))
        if netcdf_issues:
            details.append("NetCDF contract violation(s): " + "; ".join(netcdf_issues))
        raise MPASValidationError("MPAS validation failed: " + "; ".join(details))
    print(f"[OK] validated MPAS cycle: {report_path}")
    return report_path
