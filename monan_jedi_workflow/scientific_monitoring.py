"""QC, vertical departures and minimizer monitoring for completed campaigns."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import re
from collections import defaultdict

import numpy as np

from .plot_style import BLUE, TEAL, dates, save, style, time_axis


def write_csv(path, rows):
    if rows:
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def profile_rows(record, result):
    coords = result["coordinates"]
    lat = coords.get("latitude", (np.full(result["n"], np.nan), ""))[0]
    lon = coords.get("longitude", (np.full(result["n"], np.nan), ""))[0]
    lon = (lon + 180) % 360 - 180
    regions = {"Global": np.ones(result["n"], bool),
               "América do Sul": (lat >= -60) & (lat <= 15) & (lon >= -90) & (lon <= -30)}
    names = ("impactHeightRO", "height") if record["observer"] == "gnssro" else (
        ("pressure",) if record["observer"] == "sondes" else ())
    for name in names:
        if name not in coords:
            continue
        values, units = coords[name]
        unit = units.strip().lower()
        if name == "pressure" and unit in ("pa", "hpa", "mb", "mbar"):
            values = values / 100 if unit == "pa" else values
            edges = [0, 50, 100, 200, 300, 500, 700, 850, 925, 1000, 1100]
            vertical_unit = "hPa"
        elif name != "pressure" and unit in ("m", "km"):
            values = values / 1000 if unit == "m" else values
            edges = [0, 2, 5, 8, 12, 16, 20, 25, 30, 40, 60, 100]
            vertical_unit = "km"
        else:
            continue
        for region, area in regions.items():
            for low, high in zip(edges, edges[1:]):
                mask = area & (values >= low) & (values < high)
                if not mask.any():
                    continue
                b, a = result["omb"][mask], result["oma"][mask]
                yield {**record, "region": region, "coordinate": name, "vertical_unit": vertical_unit,
                       "lower": low, "upper": high, "n": len(b), "sum_omb": float(b.sum()),
                       "sum_oma": float(a.sum()), "ss_omb": float(b @ b), "ss_oma": float(a @ a)}
        break


def grouped(rows, *keys):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[key] for key in keys)].append(row)
    return groups


def render_monitoring(output, qc, profiles, evidence, selected=None, cases=()):
    output.mkdir(parents=True, exist_ok=True)
    figures = []
    write_csv(output / "qc_counts.csv", qc)
    write_csv(output / "vertical_profiles.csv", profiles)
    with style() as plt:
        def finish(fig, stem):
            save(fig, output, stem)
            plt.close(fig)
            figures.append(f"{stem}.png")

        coastline = None
        for (observer, variable, group), rows in grouped(qc, "observer", "variable", "group").items():
            fig, (top, bottom, fraction) = plt.subplots(3, 1, sharex=True, figsize=(11, 7), layout="constrained")
            cycles = sorted(grouped(rows, "cycle").items())
            times = dates([key[0] for key, _ in cycles])
            available = [rs[0]["available"] for _, rs in cycles]
            accepted = [sum(r["n"] for r in rs if r["code"] == 0) for _, rs in cycles]
            top.plot(times, available, label="Disponíveis no feedback")
            top.plot(times, accepted, label="QC = 0")
            top.legend()
            for code in sorted({str(r["code"]) for r in rows if r["code"] != 0 and r["n"]}):
                bottom.plot(times, [sum(r["n"] for r in rs if str(r["code"]) == code)
                                    for _, rs in cycles], label=f"QC {code}")
            if bottom.lines:
                bottom.legend()
            top.set(ylabel="Contagem", title=f"{observer} · {variable} · {group}")
            bottom.set_ylabel("Outros códigos / ausentes")
            fraction.plot(times, [100 * a / n if n else np.nan for a, n in zip(accepted, available)])
            fraction.set(ylabel="QC = 0 (%)", ylim=(0, 105))
            time_axis(fraction, times)
            finish(fig, slug("qc", observer, variable, group))

        keys = ("observer", "variable", "region", "coordinate", "vertical_unit", "units")
        for (observer, variable, region, coord, vertical_unit, units), rows in grouped(profiles, *keys).items():
            fig, axes = plt.subplots(1, 3, sharey=True, figsize=(10, 6), layout="constrained")
            layers = sorted(grouped(rows, "lower", "upper").items())
            y = [(lo + hi) / 2 for (lo, hi), _ in layers]
            n = np.array([sum(r["n"] for r in rs) for _, rs in layers])
            for tag, color, label in (("omb", BLUE, "O−B"), ("oma", TEAL, "O−A")):
                for ax, field, transform in zip(axes, ("sum", "ss"), (lambda x: x, np.sqrt)):
                    agg = np.array([sum(r[f"{field}_{tag}"] for r in rs) for _, rs in layers])
                    ax.plot(transform(agg / n), y, "o-", color=color, label=label)
            axes[0].axvline(0, color="grey", lw=1)
            axes[0].legend()
            axes[0].set(xlabel=f"Viés ({units})", ylabel=f"{coord} ({vertical_unit})")
            axes[1].set_xlabel(f"RMSE ({units})")
            axes[2].plot(n, y, "o-")
            axes[2].set_xlabel("Pares")
            if vertical_unit == "hPa":
                axes[0].invert_yaxis()
            fig.suptitle(f"{observer} · {variable} · {region}")
            finish(fig, slug("vertical", observer, variable, region))

        for case in cases:
            b, a = case["omb"], case["oma"]
            unit = case["units"]
            limit = max(float(np.percentile(np.abs(np.r_[b, a]), 99)), np.finfo(float).eps)
            prefix = (case["observer"], case["variable"], case["cycle"])
            fig, ax = plt.subplots(figsize=(9, 4), layout="constrained")
            edges = np.linspace(-limit, limit, 51)
            for values, label, color in ((b, "O−B", BLUE), (a, "O−A", TEAL)):
                tails = int(np.count_nonzero(np.abs(values) > limit))
                ax.hist(values, bins=edges, histtype="step", color=color, linewidth=1.7,
                        label=f"{label} · N={len(values)} · viés={values.mean():.3g} · "
                              f"RMSE={np.sqrt(np.mean(values**2)):.3g} · fora={tails}")
            ax.set(xlabel=f"Desvio ({unit})", ylabel="Contagem", title=" · ".join(prefix))
            ax.legend()
            finish(fig, slug("hist", *prefix))
            coords = case["coordinates"]
            if not {"latitude", "longitude"} <= coords.keys():
                continue
            lat, lon = coords["latitude"][0], coords["longitude"][0]
            valid = np.isfinite(lat) & np.isfinite(lon) & (np.abs(lat) <= 90) & (np.abs(lon) <= 360)
            if not valid.any():
                continue
            lon = (lon[valid] + 180) % 360 - 180
            from matplotlib.collections import LineCollection

            if coastline is None:
                path = Path(__file__).with_name("data") / "ne_110m_coastline.json"
                coastline = json.loads(path.read_text(encoding="utf-8"))["lines"]
            fig, axes = plt.subplots(1, 2, figsize=(12, 4), layout="constrained")
            for ax, values, label in zip(axes, (b, a), ("O−B", "O−A")):
                artist = ax.scatter(lon, lat[valid], c=values[valid], s=3, cmap="RdBu_r",
                                    vmin=-limit, vmax=limit, rasterized=True)
                ax.set(xlim=(-180, 180), ylim=(-90, 90), title=label, xlabel="Longitude")
                ax.add_collection(LineCollection(coastline, colors="0.35", linewidths=.35))
                ax.grid(alpha=.3)
            axes[0].set_ylabel("Latitude")
            fig.colorbar(artist, ax=axes, label=unit, extend="both")
            fig.suptitle(" · ".join(prefix))
            finish(fig, slug("departures", *prefix))

        summaries = []
        iterations = {(r["cycle"], r["outer_loop"]): r["iterations"] for r in evidence["convergence"]}
        for (outer,), records in grouped(evidence.get("cost_components", []), "outer_loop").items():
            tracks = {}
            for (cycle,), rows in grouped(records, "cycle").items():
                track = {r["iteration"]: r["residual_norm"] for r in rows
                         if r["residual_norm"] is not None and np.isfinite(r["residual_norm"])
                         and r["residual_norm"] >= 0}
                if not track:
                    continue
                first, last = min(track), max(track)
                summaries.append({"cycle": cycle, "outer_loop": outer, "iterations": iterations.get((cycle, outer)),
                                  "first_residual_iteration": first, "last_residual_iteration": last,
                                  "first_residual": track[first], "last_residual": track[last],
                                  "relative_to_first_logged": track[last] / track[first] if track[first] else None})
                if track[first] > 0:
                    tracks[cycle] = {i: v / track[first] for i, v in track.items()}
            if not tracks:
                continue
            fig, (top, bottom) = plt.subplots(2, 1, figsize=(11, 8), layout="constrained")
            series = [r for r in summaries if r["outer_loop"] == outer]
            series.sort(key=lambda r: r["cycle"])
            times = dates([r["cycle"] for r in series])
            for key, label in (("first_residual", "Primeiro registro"), ("last_residual", "Último registro")):
                top.plot(times, [r[key] for r in series], "o-", label=label)
            top.legend()
            time_axis(top, times)
            top.set_ylabel("Norma do resíduo")
            highlighted = list(tracks)[-4:] if selected not in tracks else [selected]
            reference = [t for c, t in tracks.items() if selected not in tracks or c[9:11] == selected[9:11] and c != selected]
            steps = sorted({i for t in reference for i in t})
            if steps:
                quantiles = np.array([np.percentile([t[i] for t in reference if i in t], [25, 50, 75])
                                      for i in steps])
                bottom.fill_between(steps, quantiles[:, 0], quantiles[:, 2], alpha=.2)
                bottom.plot(steps, quantiles[:, 1], label=f"Mediana · {len(reference)} ciclos")
            for cycle in highlighted:
                track = tracks[cycle]
                bottom.plot(sorted(track), [track[i] for i in sorted(track)], label=cycle)
            bottom.set_yscale("symlog", linthresh=1e-4)
            bottom.set(xlabel="Iteração registrada",
                       ylabel="Resíduo / primeiro resíduo registrado")
            bottom.legend()
            fig.suptitle(f"Minimizador · outer {outer}")
            finish(fig, f"residual_outer{outer:02d}")
        write_csv(output / "minimizer_summary.csv", summaries)
    return figures


def slug(*parts):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", "_".join(parts))
