"""Regression tests for recipe-first creation; no HPC jobs or scientific data."""
from pathlib import Path
import pytest
import yaml

from monan_jedi_workflow.configuration.recipe_config import load_recipe, resolve_settings
from monan_jedi_workflow.experiments.experiment_start import _duration, create_experiment


def test_builtin_recipe_has_documented_defaults():
    science, desc = load_recipe("mpas-jedi-3dvar")
    assert (science / "jedi.yaml").is_file()
    assert desc["defaults"]["resolution"] == "240km"
    settings = resolve_settings(desc)
    assert settings["duration"] == "PT6H"
    assert settings["observations"] == ["conv", "gpsro"]


def test_user_yaml_and_cli_precedence(tmp_path):
    _, desc = load_recipe("mpas-jedi-3dvar")
    config = tmp_path / "config.yaml"
    config.write_text("duration: P3D\n")
    settings = resolve_settings(desc, config=config, overrides={"duration": "P7D"})
    assert settings["duration"] == "P7D"
    assert settings["resolution"] == "240km"


@pytest.mark.parametrize("overrides", [
    {"resolution": "60km"}, {"levels": 72}, {"cycle": "PT3H"},
    {"mode": "warm"}, {"observations": ["conv"]},
    {"timestep": 101},
])
def test_unsupported_science_changes_fail_closed(overrides):
    _, desc = load_recipe("mpas-jedi-3dvar")
    with pytest.raises(ValueError):
        resolve_settings(desc, overrides=overrides)


def test_duration():
    assert _duration("P7D").total_seconds() == 7 * 86400
    assert _duration("PT6H").total_seconds() == 21600
    with pytest.raises(ValueError):
        _duration("PT5H")


@pytest.mark.parametrize("duration,expected", [("PT6H", 2), ("P3D", 13), ("P7D", 29)])
def test_materialization_all_background_links(tmp_path, monkeypatch, duration, expected):
    import monan_jedi_workflow.experiments.experiment_start as module

    monkeypatch.setattr(
        module, "load_project_site",
        lambda *args, **kwargs: (None, {}),
    )
    monkeypatch.setattr(
        module, "render_environment",
        lambda *args, **kwargs: "#!/bin/sh\n",
    )
    science, desc = load_recipe("mpas-jedi-3dvar")
    settings = resolve_settings(desc, overrides={"duration": duration})
    case = tmp_path / "case"
    create_experiment(case, start="2026-01-30T00:00:00Z",
                      recipe_source=science, settings=settings)
    campaign = yaml.safe_load((case / "campaign.yaml").read_text())
    assert campaign["calendar"]["end_inclusive"] is True
    assert campaign["calendar"]["interval"] == "PT6H"
    backgrounds = list((case / "work/background").glob("*"))
    assert len(backgrounds) == expected
    assert all((folder / "state.nc").is_symlink() for folder in backgrounds)
    assert all((folder / "trajectory.nc").is_symlink() for folder in backgrounds)
    assert (case / "recipe-lock.json").is_file()


def test_external_resolution_and_three_hour_contract(tmp_path, monkeypatch):
    """A fully specified scientific profile may change both mesh and cadence."""
    import shutil
    import monan_jedi_workflow.experiments.experiment_start as module
    from monan_jedi_workflow.configuration.recipe_config import select_science

    source, bundled = load_recipe("mpas-jedi-3dvar")
    recipe_dir = tmp_path / "recipes" / "custom"
    base = recipe_dir / "science"
    custom = recipe_dir / "profiles" / "60km" / "science"
    shutil.copytree(source, base)
    shutil.copytree(source, custom)
    (recipe_dir / "README.md").write_text("# Custom scientific recipe\n")
    desc = dict(bundled)
    desc["science_source"] = "science"
    desc["resolution_profiles"] = {
        "240km": bundled["resolution_profiles"]["240km"],
        "60km": {
            "mesh": "/shared/mesh-60km",
            "bmatrix": "/shared/B-60km",
            "mesh_id": "x1.40962",
            "levels": 55,
            "cycle": "PT3H",
            "duration": "P1D",
            "background_offset_hours": 1,
            "observations": ["conv", "gpsro"],
            "science_source": "profiles/60km/science",
        },
    }
    (recipe_dir / "recipe.yaml").write_text(yaml.safe_dump(desc))
    for name in ("mpas.yaml", "initialization/mpas.yaml"):
        path = custom / name
        doc = yaml.safe_load(path.read_text())
        mpas = doc["mpas"]
        mpas["lead_hours"] = 3
        mpas["forecast_contract"]["run_hours"] = 3
        mpas["forecast_contract"]["da_state_interval_hours"] = 1
        path.write_text(yaml.safe_dump(doc, sort_keys=False))
    path = custom / "jedi.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["jedi"]["cycle"].update(step_hours=3, window_hours=3, background_offset_hours=-1)
    path.write_text(yaml.safe_dump(doc, sort_keys=False))

    base_science, loaded = load_recipe(recipe_dir)
    settings = resolve_settings(loaded, overrides={"resolution": "60km"})
    assert settings["cycle"] == "PT3H"
    assert settings["duration"] == "P1D"
    selected = select_science(recipe_dir, settings, base_science)
    assert selected == custom
    monkeypatch.setattr(module, "load_project_site", lambda *args, **kwargs: (None, {}))
    monkeypatch.setattr(module, "render_environment", lambda *args, **kwargs: "#!/bin/sh\n")
    case = tmp_path / "case"
    create_experiment(case, start="2026-01-30T03:00:00Z",
                      recipe_source=selected, settings=settings)
    campaign = yaml.safe_load((case / "campaign.yaml").read_text())
    assert campaign["calendar"]["interval"] == "PT3H"
    assert campaign["calendar"]["end"] == "2026-01-31T03:00:00Z"
    assert len(list((case / "work/background").glob("*"))) == 9
    trajectory = (case / "work/background/20260130T030000Z/trajectory.nc")
    assert trajectory.is_symlink()
    assert "2026-01-30_02.00.00.nc" in str(trajectory.readlink())


def test_covariance_override_is_explicit_and_preserved():
    _, desc = load_recipe("mpas-jedi-3dvar")
    path = "/shared/experiment-specific-B"
    settings = resolve_settings(desc, overrides={"bmatrix": path})
    assert settings["bmatrix"] == path
    assert settings["profile"]["bmatrix"] != path


def test_builtin_resources_follow_loaded_source_and_not_namespace_search_path():
    """Editable installs may resolve importlib.resources into stale site-packages.

    The descriptors and science tree must belong to the code actually imported.
    """
    import monan_jedi_workflow.configuration.recipe_config as module

    from monan_jedi_workflow import recipes
    root = Path(recipes.__file__).resolve().parent.parent
    assert module.recipe_directory("mpas-jedi-3dvar") == root / "recipes" / "mpas-jedi-3dvar"
    science, descriptor = module.load_recipe("mpas-jedi-3dvar")
    assert science == root / "recipes" / "mpas-jedi-3dvar" / "science"
    assert (science / "initialization" / "wps.yaml").is_file()
    assert (root / "recipes" / "mpas-jedi-3dvar" / "recipe.yaml").is_file()
    assert descriptor["name"] == "mpas-jedi-3dvar"


def test_builtin_recipe_is_self_contained():
    """A recipe must not depend on legacy catalog/reference-20250901."""
    import monan_jedi_workflow.configuration.recipe_config as module
    source, descriptor = module.load_recipe("mpas-jedi-3dvar")
    root = module.recipe_directory("mpas-jedi-3dvar")
    assert descriptor["science_source"] == "science"
    assert source.parent == root
    assert (source / "jedi.yaml").is_file()
    assert (source / "mpas.yaml").is_file()
    assert (source / "obs2ioda.yaml").is_file()
    assert (source / "runtime-skeleton").is_dir()
    assert (source / "runners").is_dir()
    assert (source / "templates" / "variational.yaml").is_file()


def test_legacy_catalog_alias_uses_canonical_science_tree():
    """Compatibility without storing duplicate copies of science files."""
    from monan_jedi_workflow.configuration.platform_config import reference
    from monan_jedi_workflow.configuration.recipe_config import load_recipe
    source, _ = load_recipe("mpas-jedi-3dvar")
    assert reference("catalog:reference-20250901/jedi.yaml", Path.cwd()) == source / "jedi.yaml"
    assert reference("catalog:reference-20250901", Path.cwd()) == source
    assert not (source.parents[2] / "catalog" / "reference-20250901").exists()


def test_timestep_override_is_materialized_in_full_resolution_templates(tmp_path, monkeypatch):
    """A new case may explicitly vary MPAS dt without altering its source recipe."""
    import monan_jedi_workflow.experiments.experiment_start as module

    science, desc = load_recipe("mpas-jedi-3dvar")
    settings = resolve_settings(desc, overrides={"timestep": 600})
    assert settings["timestep"] == 600
    monkeypatch.setattr(module, "load_project_site", lambda *args, **kwargs: (None, {}))
    monkeypatch.setattr(module, "render_environment", lambda *args, **kwargs: "#!/bin/sh\\n")
    case = tmp_path / "changed-dt"
    create_experiment(
        case, start="2026-01-30T00:00:00Z",
        recipe_source=science, settings=settings,
    )
    from monan_jedi_workflow.experiments.scientific_parameters import _FULL_RESOLUTION_TEMPLATES
    for name in _FULL_RESOLUTION_TEMPLATES:
        generated = (case / "science" / name).read_text()
        assert "config_dt = 600" in generated
        assert "config_dt = 1200" in (science / name).read_text()
    # The separate inner mesh has a different timestep; do not guess/change it.
    inner = (case / "science/templates/namelist.atmosphere.inner.in").read_text()
    assert "config_dt = 1800.0" in inner
    assert yaml.safe_load((case / "campaign.yaml").read_text())["calendar"]["interval"] == "PT6H"


def test_timestep_override_fails_before_case_creation_for_inconsistent_templates(tmp_path, monkeypatch):
    """No half-configured case if science templates disagree about MPAS dt."""
    import shutil
    import monan_jedi_workflow.experiments.experiment_start as module
    source, desc = load_recipe("mpas-jedi-3dvar")
    science = tmp_path / "science"
    shutil.copytree(source, science)
    template = science / "templates/namelist.atmosphere.jedi.in"
    template.write_text(template.read_text().replace("config_dt = 1200.0", "config_dt = 900.0"))
    settings = resolve_settings(desc, overrides={"timestep": 600})
    monkeypatch.setattr(module, "load_project_site", lambda *args, **kwargs: (None, {}))
    case = tmp_path / "invalid-dt"
    with pytest.raises(ValueError, match="different original config_dt"):
        create_experiment(case, recipe_source=science, settings=settings)
    assert not case.exists()


def test_shared_science_60km_geometry_and_timing(tmp_path, monkeypatch):
    import monan_jedi_workflow.experiments.experiment_start as module

    source, descriptor = load_recipe("mpas-jedi-3dvar")
    settings = resolve_settings(descriptor, overrides={"resolution": "60km", "timestep": 300})
    monkeypatch.setattr(module, "load_project_site", lambda *a, **kw: (None, {}))
    monkeypatch.setattr(module, "render_environment", lambda *a, **kw: "#!/bin/sh\n")
    case = tmp_path / "case-60km"
    create_experiment(case, recipe_source=source, settings=settings)
    science = case / "science"
    for path in science.rglob("*"):
        if path.is_file() and path.suffix in {".in", ".yaml"}:
            assert "10242" not in path.read_text(), path
    jedi = yaml.safe_load((science / "jedi.yaml").read_text())["jedi"]
    assert jedi["variables"]["model_tstep"] == "PT5M0S"
    assert jedi["analysis_base_state"]["template_fields_target"] == "templateFields.163842.nc"
    assert jedi["variables"]["bmatrix_root"].endswith("x1.163842_60km/55levels")
    assert jedi["pbs"]["mpiprocs"] == 128
    assert "config_dt = 300" in (science / "templates/namelist.atmosphere.inner.in").read_text()
    assert "config_len_disp = 60000.0" in (
        science / "templates/namelist.atmosphere.cycling.in"
    ).read_text()
