"""Campaign-report tables and figures from paired feedback and endpoint QC."""
from collections import defaultdict
from math import sqrt

import numpy as np

from .plot_style import BLUE, TEAL, dates, save, style, time_axis
from .scientific_monitoring import slug, write_csv


def render_report_observations(output, paired, qc, provenance, cycles):
    """Export finite-observation counts without equating QC pass to solver use."""
    output.mkdir(parents=True, exist_ok=True)
    keys = ("cycle", "observer", "variable")
    paired_by_key = {tuple(r[k] for k in keys): r for r in paired}
    endpoint = {}
    for r in provenance:
        final = "EffectiveQC" + r["analysis_group"][4:]
        groups = r["qc_groups"]
        if final in groups or groups == ["EffectiveQC"]:
            endpoint[tuple(r[k] for k in keys)] = final if final in groups else "EffectiveQC"

    counts = {}
    for r in qc:
        key = tuple(r[k] for k in keys)
        if r["group"] != endpoint.get(key):
            continue
        row = counts.setdefault(key, dict(zip(keys, key), qc_group=r["group"],
                                          total_finite=int(r["available"]), qc_pass=0,
                                          qc_rejected=0, qc_missing=0, paired=0))
        code = str(r["code"])
        field = "qc_missing" if code == "missing" else "qc_pass" if code == "0" else "qc_rejected"
        row[field] += int(r["n"])
        row["paired"] = int(paired_by_key.get(key, {}).get("n", 0))
    counts_rows = [counts[k] for k in sorted(counts)]
    write_csv(output / "observation_inventory.csv", counts_rows)
    series = []
    for key, row in sorted(paired_by_key.items()):
        values = {k: row[k] for k in (*keys, "units", "n", "omb_bias", "oma_bias",
                                     "omb_rmse", "oma_rmse")}
        for prefix in ("omb", "oma"):
            rmse, bias = (float(row[f"{prefix}_{m}"]) for m in ("rmse", "bias"))
            values[f"{prefix}_std"] = sqrt(max(rmse**2 - bias**2, 0))
        series.append(values)
    write_csv(output / "departure_series.csv", series)
    grouped = defaultdict(dict)
    for row in series:
        grouped[(row["observer"], row["variable"], row["units"])][row["cycle"]] = row

    figures = []
    times = dates(cycles)
    with style() as plt:
        for (observer, variable, units), rows in sorted(grouped.items()):
            fig, axes = plt.subplots(5, 1, figsize=(11, 9), sharex=True, layout="constrained")
            fig.suptitle(f"{observer} · {variable} ({units})")
            for ax, metric, label in zip(axes, ("bias", "rmse", "std"), ("Viés", "RMSE", "Desvio padrão")):
                for prefix, color, name in (("omb", BLUE, "O−B"), ("oma", TEAL, "O−A")):
                    ax.plot(times, [float(rows.get(c, {}).get(f"{prefix}_{metric}", np.nan))
                                    for c in cycles], color=color, lw=1, label=name)
                ax.set_ylabel(label)
            axes[0].legend()
            for field, label in (("total_finite", "Total finito"), ("qc_pass", "QC final = 0"),
                                 ("qc_rejected", "QC final ≠ 0"), ("qc_missing", "QC ausente")):
                axes[3].plot(times, [counts.get((c, observer, variable), {}).get(field, np.nan)
                                      for c in cycles], lw=1, label=label)
            axes[3].set_ylabel("Valores no feedback")
            axes[3].legend(ncol=2, fontsize=8)
            axes[4].plot(times, [float(rows.get(c, {}).get("n", np.nan)) for c in cycles], lw=1)
            axes[4].set_ylabel("Pares O−B/O−A")
            time_axis(axes[4], times)
            stem = slug("series", observer, variable)
            save(fig, output, stem)
            plt.close(fig)
            figures.append(stem + ".png")
    return figures
