"""Read-only resolution readiness contracts for external scientific recipes."""
from __future__ import annotations

import shutil
from pathlib import Path
import yaml

from monan_jedi_workflow.configuration.recipe_config import load_recipe
from monan_jedi_workflow.validation.resolution_audit import audit_resolution, format_audit
from monan_jedi_workflow.cli.unified_cli import _experiment


def test_reference_resolution_static_audit_passes():
    assert audit_resolution("mpas-jedi-3dvar", "240km") == []


def test_bundled_60km_static_audit_passes():
    assert audit_resolution("mpas-jedi-3dvar", "60km") == []


def test_missing_resolution_is_explicit(capsys):
    assert _experiment(["recipes", "audit", "mpas-jedi-3dvar", "--resolution", "15km"]) == 2
    assert "No scientific resolution_profiles entry" in capsys.readouterr().out


def test_copied_240km_tree_is_not_accepted_as_60km(tmp_path):
    source, reference = load_recipe("mpas-jedi-3dvar")
    recipe = tmp_path / "external"
    profile_science = recipe / "profiles" / "60km" / "science"
    shutil.copytree(source, profile_science)
    (recipe / "README.md").write_text("# Independent scientific recipe\n")
    descriptor = {
        **reference,
        "science_source": "profiles/60km/science",
        "resolution_profiles": {
            "60km": {
                "mesh": "/scientific/60km/mesh",
                "bmatrix": "/scientific/60km/covariance",
                "mesh_id": "mesh-60km",
                "mpi_ranks": 128,
                "levels": 55,
                "cycle": "PT6H",
                "observations": ["conv", "gpsro"],
                "science_source": "profiles/60km/science",
            },
        },
    }
    (recipe / "recipe.yaml").write_text(yaml.safe_dump(descriptor))
    errors = audit_resolution(recipe, "60km")
    assert any("retains 240km mesh identifier" in item for item in errors)
    assert any("partition does not match" in item for item in errors)
    assert "No experiment was created" in format_audit(recipe, "60km")
    assert not (tmp_path / "case").exists()


def test_incomplete_external_science_profile_reports_missing_directory(tmp_path):
    recipe = tmp_path / "external"
    recipe.mkdir()
    (recipe / "README.md").write_text("# External recipe\n")
    (recipe / "science").mkdir()
    (recipe / "recipe.yaml").write_text(yaml.safe_dump({
        "schema_version": 1,
        "name": "external",
        "science_source": "science",
        "defaults": {"resolution": "60km"},
        "resolution_profiles": {"60km": {
            "mesh": "/mesh", "bmatrix": "/b", "mesh_id": "mesh-60km",
            "levels": 55, "cycle": "PT6H", "observations": ["conv"],
            "science_source": "science",
        }},
    }))
    errors = audit_resolution(recipe, "60km")
    assert any("missing" in item.lower() for item in errors)
