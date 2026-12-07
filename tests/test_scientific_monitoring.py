from netCDF4 import Dataset

from monan_jedi_workflow.diagnostics.scientific_feedback import paired_feedback
from monan_jedi_workflow.diagnostics.scientific_monitoring import profile_rows, render_monitoring


def test_monitoring_keeps_qc_denominator_and_renders_profiles(tmp_path):
    path = tmp_path / "feedback.nc4"
    with Dataset(path, "w") as ds:
        ds.createDimension("Location", 3)
        for group, values in {
            "ObsValue": [280, 281, 282],
            "hofx0": [282, 282, 290],
            "hofx1": [281, 281, 290],
            "EffectiveQC0": [0, 0, 15],
            "EffectiveQC1": [0, 15, 15],
        }.items():
            var = ds.createGroup(group).createVariable("airTemperature", "f8", ("Location",))
            var[:] = values
            if group == "ObsValue":
                var.units = "K"
        meta = ds.createGroup("MetaData")
        for name, values, unit in (
            ("pressure", [85000, 60000, 60000], "Pa"),
            ("latitude", [-20, -20, -20], "degrees_north"),
            ("longitude", [-50, -50, -50], "degrees_east"),
        ):
            var = meta.createVariable(name, "f8", ("Location",))
            var[:] = values
            var.units = unit

    row = {"cycle": "20260206T000000Z", "observer": "sondes", "variable": "airTemperature"}
    result = paired_feedback(path, row["variable"], monitoring=True)
    assert result["n"] == 1
    qc = [row | item for item in result["qc_counts"]]
    assert any(r["code"] == 15 and r["n"] == 2 and r["available"] == 3 for r in qc)
    profiles = list(profile_rows(row | {"units": "K"}, result))
    assert {r["region"] for r in profiles} == {"Global", "América do Sul"}
    assert all(r["lower"] == 850 and r["ss_omb"] == 4 for r in profiles)
    names = render_monitoring(tmp_path, qc, profiles, {"convergence": []},
                              row["cycle"], [row | result])
    assert len(names) == 6
    assert all((tmp_path / name).is_file() for name in names)


def test_latitude_statistics_preserve_gaps_and_layer_moments(tmp_path):
    import numpy as np

    from monan_jedi_workflow.diagnostics.scientific_monitoring import latitude_rows, render_latitude

    cycles = ["20260205T120000Z", "20260205T180000Z", "20260206T000000Z"]
    result = {"coordinates": {"latitude": (np.array([-20., 90., np.nan]), "degrees_north"),
                              "pressure": (np.array([85000., 50000., 60000.]), "Pa")},
              "omb": np.array([2., -3., 5.]), "oma": np.array([1., -2., 5.])}
    record = {"observer": "sondes", "variable": "airTemperature", "units": "K", "cycle": cycles[2]}
    rows = list(latitude_rows(record, result))
    assert len(rows) == 4
    assert sum(r["n"] for r in rows if r["coordinate"] == "column") == 2
    assert any(r["lat_upper"] == 90 and r["lower"] == 500 and r["ss_omb"] == 9 for r in rows)
    names = render_latitude(tmp_path, rows, cycles)
    assert names == ["latitude_column_sondes_airTemperature.png", "latitude_pressure_sondes_airTemperature.png"]
