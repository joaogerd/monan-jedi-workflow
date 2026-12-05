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


def timestep_replacements(science_source: Path, timestep: int, *, edits=None, same_mesh_inner=False) -> dict[str, str]:
    """Build exact timestep changes; reject partially incompatible recipes.

    The inner timestep is changed only for the shared single-mesh contract.
    """
    if type(timestep) is not int or timestep <= 0:
        raise ValueError("MPAS timestep must be a positive integer in seconds")
    root = Path(science_source)
    originals: dict[str, tuple[str, str]] = {}
    templates = _FULL_RESOLUTION_TEMPLATES
    if same_mesh_inner:
        templates += ("templates/namelist.atmosphere.inner.in",)
    for relative in templates:
        path = root / relative
        if not path.is_file():
            raise ValueError(f"MPAS timestep override needs scientific template: {relative}")
        text = (edits or {}).get(relative)
        if text is None:
            text = path.read_text(encoding="utf-8")
        matches = list(_DT.finditer(text))
        if len(matches) != 1:
            raise ValueError(
                f"MPAS timestep override needs exactly one config_dt in {relative}"
            )
        originals[relative] = (text, matches[0][2])
    if len({float(originals[name][1]) for name in _FULL_RESOLUTION_TEMPLATES}) != 1:
        raise ValueError(
            "MPAS full-resolution templates have different original config_dt; "
            "supply a compatible custom science recipe instead of guessing"
        )
    return {
        relative: _DT.sub(lambda m: m[1] + str(timestep) + m[3], text, count=1)
        for relative, (text, _old) in originals.items()
    }


def apply_science_edits(science_root: Path, replacements: dict[str, str]) -> None:
    """Materialize the validated replacements in a new experiment copy only."""
    for relative, content in replacements.items():
        (Path(science_root) / relative).write_text(content, encoding="utf-8")


def geometry_replacements(source: Path, template_mesh: str, profile: dict) -> dict[str, str]:
    """Bind MPAS filenames and resolution-dependent diffusion in a shared science tree."""
    mesh_id = profile["mesh_id"]
    for name in (template_mesh, mesh_id):
        if not isinstance(name, str) or not re.fullmatch(r"x[0-9]+\.[0-9]+", name):
            raise ValueError("Shared MPAS science requires mesh IDs such as x1.163842")
    length = profile.get("diffusion_length_m")
    if type(length) is not int or length <= 0:
        raise ValueError("Geometry binding requires a positive diffusion_length_m")
    ranks = profile.get("mpi_ranks")
    if type(ranks) is not int or ranks <= 0:
        raise ValueError("Geometry binding requires positive mpi_ranks")

    levels = profile.get("levels")
    if type(levels) is not int or levels <= 0:
        raise ValueError("Geometry binding requires positive levels")

    result = {}
    mesh = re.compile(r"(?<![\w.])" + re.escape(template_mesh) + r"(?=\.)")
    fields = re.compile(r"(?<![\w.])templateFields\." + template_mesh.split(".")[1] + r"(?=\.nc)")
    diffusion = re.compile(r"(?m)^([ \t]*config_len_disp[ \t]*=[ \t]*)[0-9]+(?:\.[0-9]+)?")
    for path in source.rglob("*"):
        if not path.is_file() or path.suffix not in {".yaml", ".in"}:
            continue
        relative = path.relative_to(source).as_posix()
        original = path.read_text(encoding="utf-8")
        updated = re.sub(
            mesh.pattern + r"\.graph\.info\.part\.[0-9]+(?![0-9])",
            f"{mesh_id}.graph.info.part.{ranks}", original,
        )
        updated = mesh.sub(mesh_id, updated)
        updated = fields.sub("templateFields." + mesh_id.split(".")[1], updated)
        if relative in (*_FULL_RESOLUTION_TEMPLATES, "templates/namelist.atmosphere.inner.in"):
            updated, count = diffusion.subn(lambda m: m[1] + f"{length}.0", updated)
            if count != 1:
                raise ValueError(f"Expected one config_len_disp in {relative}")
        if relative == "initialization/templates/namelist.init_atmosphere.in":
            updated, count = re.subn(
                r"(?m)^([ \t]*config_nvertlevels[ \t]*=[ \t]*)[0-9]+",
                lambda match: match[1] + str(levels), updated,
            )
            if count != 1:
                raise ValueError(f"Expected one config_nvertlevels in {relative}")
        if updated != original:
            result[relative] = updated
    return result


def minimization_template(text: str, inner_loops: list[int] | None,
                          gradient_reduction: float | None) -> str:
    """Repeat a single outer block while preserving JEDI runtime placeholders."""
    section = re.search(r"(?m)^variational:[ \t]*\n(?:^[ \t].*\n)*", text)
    if section is None:
        raise ValueError("Missing variational section in JEDI template")
    fragment = section[0]
    iterations = re.search(r"(?m)^  iterations:[ \t]*\n((?:^  - .*\n|^    .*\n)+)", fragment)
    if iterations is None:
        raise ValueError("Missing variational.iterations in JEDI template")
    block = iterations[1]
    count_pattern = r"(?m)^(    ninner: )[0-9]+[ \t]*$"
    tolerance_pattern = r"(?m)^(    gradient norm reduction: )\S+[ \t]*$"
    entries = len(re.findall(r"(?m)^  - ", block))
    if len(re.findall(count_pattern, block)) != entries or len(re.findall(tolerance_pattern, block)) != entries:
        raise ValueError("Every outer loop must declare ninner and gradient norm reduction")
    if gradient_reduction is not None:
        block = re.sub(tolerance_pattern,
                       lambda match: match[1] + f"{float(gradient_reduction):.11e}", block)
    if inner_loops is not None:
        if entries != 1:
            raise ValueError("Changing outer loops requires a recipe with one reusable outer block")
        block = "".join(re.sub(count_pattern, lambda match: match[1] + str(count), block)
                        for count in inner_loops)
    start = section.start() + iterations.start(1)
    end = section.start() + iterations.end(1)
    return text[:start] + block + text[end:]
