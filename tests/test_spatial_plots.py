

def test_campaign_increment_variance_groups_by_hour(tmp_path, monkeypatch):
    import numpy as np
    from monan_jedi_workflow import spatial_plots as plots

    cycles = ["20260130T000000Z", "20260130T060000Z", "20260131T000000Z"]
    def read_increment(case, cycle, stamp, levels, mesh):
        value = {cycles[0]: 1., cycles[1]: 100., cycles[2]: 5.}[cycle]
        return np.array([0.]), np.array([0.]), np.full((3, len(levels), 1), value)

    captured = {}
    def capture(fig, output, name):
        captured[name] = [ax.collections[0].get_array()[0] for ax in fig.axes[:3]]

    monkeypatch.setattr(plots, "increments", read_increment)
    monkeypatch.setattr("monan_jedi_workflow.plot_style.save", capture)
    products = plots.render_campaign_increments(tmp_path, cycles, None, [500], tmp_path)
    assert products["cycles_by_hour"] == {"00": 2, "06": 1}
    assert captured == {"incremento_20260131T000000Z_500hPa": [5.] * 3,
                        "variancia_incremento_00UTC_500hPa": [4.] * 3}
