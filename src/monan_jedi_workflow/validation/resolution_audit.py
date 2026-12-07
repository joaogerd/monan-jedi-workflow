"""Read-only readiness audit for resolution-specific MPAS-JEDI recipes.

This tool distinguishes a selectable scientific profile from a validated
simulation. It never creates cases, downloads data or submits HPC jobs.
"""
from __future__ import annotations

from pathlib import Path
import re

from monan_jedi_workflow.configuration.recipe_config import load_recipe, recipe_directory, select_science


_REQUIRED = (
    "jedi.yaml", "mpas.yaml", "obs2ioda.yaml",
    "initialization/mpas.yaml", "initialization/mpas_init.yaml",
    "initialization/wps.yaml",
)
_BASELINE_TOKENS = (
    "x1.10242",
    "x1.10242_240km",
)


def audit_resolution(recipe: str | Path, resolution: str) -> list[str]:
    """Return actionable blockers (empty means static checks only passed).

    The report deliberately never certifies scientific correctness: a
    passing static audit still needs real assets, runtime and PBS validation.
    """
    problems: list[str] = []
    try:
        base, descriptor = load_recipe(recipe)
    except (ValueError, OSError) as error:
        return [str(error)]
    profiles = descriptor.get("resolution_profiles", {})
    if not isinstance(profiles, dict) or resolution not in profiles:
        return [f"No scientific resolution_profiles entry for {resolution!r}"]
    profile = profiles[resolution]
    if not isinstance(profile, dict):
        return [f"resolution_profiles.{resolution} must be a mapping"]
    for key in ("mesh", "bmatrix", "mesh_id", "levels", "cycle", "observations"):
        if key not in profile or profile[key] in (None, "", []):
            problems.append(f"resolution_profiles.{resolution}.{key} is missing")
    if resolution != descriptor["defaults"].get("resolution") and not (
        profile.get("science_source") or profile.get("bind_geometry")
    ):
        problems.append(f"{resolution} needs a complete science_source directory")
        return problems
    settings = {"profile": profile}
    try:
        source = select_science(recipe, settings, base)
    except (ValueError, OSError) as error:
        problems.append(str(error))
        return problems
    for name in _REQUIRED:
        if not (source / name).is_file():
            problems.append(f"missing required scientific file: {name}")
    if problems:
        return problems
    if profile.get("bind_geometry"):
        from monan_jedi_workflow.experiments.scientific_parameters import geometry_replacements, timestep_replacements
        try:
            edits = geometry_replacements(source, descriptor.get("geometry_template_mesh"), profile)
            timestep_replacements(source, profile.get("timestep") or 1,
                                  edits=edits, same_mesh_inner=True)
        except (ValueError, OSError) as error:
            problems.append(str(error))
        return problems
    if resolution != "240km":
        # An independent non-reference science tree must not silently carry
        # hardcoded reference mesh filenames into a different resolution.
        for path in sorted(source.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            if path.suffix.lower() not in {".yaml", ".yml", ".in", ".sh"}:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                problems.append(f"unable to inspect scientific file: {path.relative_to(source)}")
                continue
            for token in _BASELINE_TOKENS:
                if token in text:
                    problems.append(
                        f"{path.relative_to(source)} retains 240km mesh identifier {token!r}"
                    )
                    break
        for name in ("mpas.yaml", "initialization/mpas.yaml"):
            import yaml
            section = yaml.safe_load((source / name).read_text()).get("mpas", {})
            contract = section.get("forecast_contract", {})
            ranks = profile.get("mpi_ranks")
            if isinstance(ranks, int) and contract.get("mpi_ranks") != ranks:
                problems.append(
                    f"{name}: forecast_contract.mpi_ranks must agree with profile mpi_ranks={ranks}"
                )
            if isinstance(profile.get("mesh_id"), str):
                partition = str(contract.get("partition", ""))
                if profile["mesh_id"] not in partition:
                    problems.append(
                        f"{name}: forecast_contract.partition does not match {profile['mesh_id']}"
                    )
        # Values can be valid for another resolution only after review, not
        # automatically inferred from horizontal grid spacing.
        for name in ("templates/namelist.atmosphere.cycling.in",
                     "templates/namelist.atmosphere.initial.in"):
            path = source / name
            if path.is_file() and "config_len_disp = 240000.0" in path.read_text():
                problems.append(
                    f"{name}: review 240 km-specific config_len_disp and dynamics settings"
                )
    return problems


def format_audit(recipe: str | Path, resolution: str) -> str:
    problems = audit_resolution(recipe, resolution)
    heading = f"Science readiness: {recipe} / {resolution}"
    if problems:
        return heading + "\n" + "\n".join(f"[BLOCKED] {problem}" for problem in problems) + (
            "\n[NOTE] No experiment was created or submitted."
        )
    return heading + (
        "\n[OK] Static profile and file consistency checks passed."
        "\n[NOTE] This does NOT validate file availability, NetCDF compatibility,"
        " covariance B, MPI partitions, model stability or forecast skill."
    )
