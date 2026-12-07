"""User-facing CLI guard for cycle-safe observation commands."""

from __future__ import annotations

import sys
from pathlib import Path

from monan_jedi_workflow.cli import cli_extended
from monan_jedi_workflow.experiments.campaign import load_campaign_spec
from monan_jedi_workflow.experiments.corrected_campaign import _cycles, _iso
from monan_jedi_workflow.observations.obs_cycle_inputs import ObservationInputError
from monan_jedi_workflow.stages.obs_cycle_stage import (
    check_obs_cycle_sources,
    doctor_obs2ioda_resolved,
    prepare_obs2ioda_resolved,
    run_obs2ioda_resolved,
)
from monan_jedi_workflow.configuration.stage_config import StageConfigurationError


def format_error(message: str) -> str:
    return f"MONAN-JEDI workflow stopped\n{message}"


def _check_campaign_observations(config: Path) -> None:
    spec = load_campaign_spec(config)
    cycles = _cycles(spec.start_cycle, spec.end_cycle, spec.cycle_interval_hours)[1:]
    resolved = 0
    for cycle in cycles:
        resolved += len(check_obs_cycle_sources(spec.obs2ioda_config.parent, _iso(cycle)))
    suffix = f"; {resolved} dated path(s) resolved by cycle" if resolved else ""
    print(f"  [OK  ] observation cycle consistency: {len(cycles)} cycles{suffix}")


def _dispatch(args: list[str]) -> int:
    if args and args[0] in {"obs2ioda-doctor", "obs2ioda-prepare", "obs2ioda-run"}:
        cycle_index = args.index("--cycle")
        cycle = args[cycle_index + 1]
        config_dir = Path(args[1])
        if args[0] == "obs2ioda-doctor":
            doctor_obs2ioda_resolved(config_dir, cycle)
        elif args[0] == "obs2ioda-prepare":
            prepare_obs2ioda_resolved(config_dir, cycle, refresh="--refresh" in args)
        else:
            run_obs2ioda_resolved(config_dir, cycle, force="--force" in args)
        return 0
    if len(args) >= 3 and args[0] == "campaign" and args[1] in {"check", "create", "run"}:
        _check_campaign_observations(Path(args[2]))
    return cli_extended.main(args)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        return _dispatch(args)
    except (ObservationInputError, StageConfigurationError, FileNotFoundError) as error:
        print(format_error(str(error)), file=sys.stderr)
        return 2
    except RuntimeError as error:
        if args and args[0].startswith("obs2ioda-"):
            print(format_error(str(error)), file=sys.stderr)
            return 2
        raise
