"""Explicit, reversible scientific-parameter preparation for MPAS recipes.

The user-selected forecast timestep is applied to full-resolution atmosphere
templates. Inner-grid dynamics are separate scientific configurations and are
never silently modified.
"""
from __future__ import annotations

from pathlib import Path
import re


_FULL_RESOLUTION_TEMPLATES = (
    "templates/namelist.atmosphere.initial.in",
    "templates/namelist.atmosphere.cycling.in",
    "templates/namelist.atmosphere.jedi.in",
    "templates/namelist.atmosphere.outer.in",
)
_DT = re.compile(r"(?m)^([ \t]*config_dt[ \t]*=[ \t]*)([0-9]+(?:\.[0-9]+)?)([ \t]*(?:!.*)?)$")


def timestep_replacements(science_source: Path, timestep: int) -> dict[str, str]:
    """Build exact timestep changes; reject partially incompatible recipes.

    Only the four full-resolution MPAS templates participate. The finer inner
    grid has a separate timestep and must be supplied by the science recipe.
    """
    if type(timestep) is not int or timestep <= 0:
        raise ValueError("MPAS timestep must be a positive integer in seconds")
    root = Path(science_source)
    originals: dict[str, tuple[str, str]] = {}
    for relative in _FULL_RESOLUTION_TEMPLATES:
        path = root / relative
        if not path.is_file():
            raise ValueError(f"MPAS timestep override needs scientific template: {relative}")
        text = path.read_text(encoding="utf-8")
        matches = list(_DT.finditer(text))
        if len(matches) != 1:
            raise ValueError(
                f"MPAS timestep override needs exactly one config_dt in {relative}"
            )
        originals[relative] = (text, matches[0][2])
    if len({float(entry[1]) for entry in originals.values()}) != 1:
        raise ValueError(
            "MPAS full-resolution templates have different original config_dt; "
            "supply a compatible custom science recipe instead of guessing"
        )
    return {
        relative: _DT.sub(lambda m: m[1] + str(timestep) + m[3], text, count=1)
        for relative, (text, _old) in originals.items()
    }


def apply_timestep(science_root: Path, replacements: dict[str, str]) -> None:
    """Materialize the validated replacements in a new experiment copy only."""
    for relative, content in replacements.items():
        (Path(science_root) / relative).write_text(content, encoding="utf-8")
