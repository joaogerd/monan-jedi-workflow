import numpy as np
import pytest

from monan_jedi_workflow.synoptic_departures import accumulate, render_synoptic


def test_synoptic_moments_pool_pairs_by_hour(tmp_path):
    pytest.importorskip("matplotlib")
    totals = {}
    record = {"observer": "superficie", "variable": "stationPressure", "units": "Pa"}
    result = {
        "coordinates": {"latitude": (np.array([90., 90.]), "degrees_north"),
                        "longitude": (np.array([180., -180.]), "degrees_east")},
        "omb": np.array([2., 4.]), "oma": np.array([1., 3.]),
    }
    for cycle in ("20260130T000000Z", "20260131T000000Z", "20260131T060000Z"):
        accumulate(totals, record | {"cycle": cycle}, result)
    assert [key[3] for key in totals] == ["00", "06"]
    n, b, a, bb, aa = next(iter(totals.values()))[:, -1, 0]
    assert (n, b / n, a / n, bb / n - (b / n)**2, aa / n - (a / n)**2) == (4, 3, 2, 1, 1)
    figures = render_synoptic(tmp_path, totals)
    assert len(figures) == 3
    assert any("_per_odo_completo_" in name for name in figures)
    assert {path.name for path in tmp_path.glob("*.png")} == set(figures)
