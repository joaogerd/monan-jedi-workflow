"""QC, vertical departures and minimizer monitoring for completed campaigns."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import re
from collections import defaultdict

import numpy as np

from monan_jedi_workflow.diagnostics.plot_style import BLUE, TEAL, dates, save, style, time_axis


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
    vertical = vertical_coordinate(record["observer"], coords)
    if vertical is not None:
        name, vertical_unit, values, edges = vertical
        for region, area in regions.items():
            for low, high in zip(edges, edges[1:]):
                mask = area & (values >= low) & (values < high)
                if not mask.any():
                    continue
                b, a = result["omb"][mask], result["oma"][mask]
                yield {**record, "region": region, "coordinate": name, "vertical_unit": vertical_unit,
                       "lower": low, "upper": high, "n": len(b), "sum_omb": float(b.sum()),
                       "sum_oma": float(a.sum()), "ss_omb": float(b @ b), "ss_oma": float(a @ a)}


def vertical_coordinate(observer, coords):
    names = ("impactHeightRO", "height") if observer == "gnssro" else (
        ("pressure",) if observer == "sondes" else ())
    for name in names:
        if name not in coords:
            continue
        values, units = coords[name]
        unit = units.strip().lower()
        if name == "pressure" and unit in ("pa", "hpa", "mb", "mbar"):
            values = values / 100 if unit == "pa" else values
            edges = PRESSURE_EDGES
            vertical_unit = "hPa"
        elif name != "pressure" and unit in ("m", "km"):
            values = values / 1000 if unit == "m" else values
            edges = HEIGHT_EDGES
            vertical_unit = "km"
        else:
            continue
        return name, vertical_unit, values, edges
    return None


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
                path = Path(__file__).resolve().parents[1] / "data" / "ne_110m_coastline.json"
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


LATITUDE_EDGES = np.arange(-90, 91, 10)
PRESSURE_EDGES = [0, 50, 100, 200, 300, 500, 700, 850, 925, 1000, 1100]
HEIGHT_EDGES = [0, 2, 5, 8, 12, 16, 20, 25, 30, 40, 60, 100]
STATISTICS = ("n", "sum_omb", "sum_oma", "ss_omb", "ss_oma")


def latitude_rows(record, result):
    """Accumulate paired departures by cycle, latitude and optional layer."""
    coords = result["coordinates"]
    if "latitude" not in coords:
        return
    lat = coords["latitude"][0]
    b, a = result["omb"], result["oma"]
    valid_lat = np.isfinite(lat) & (np.abs(lat) <= 90)
    bands = np.clip(np.searchsorted(LATITUDE_EDGES, lat, side="right") - 1, 0, 17)
    vertical = vertical_coordinate(record["observer"], coords)
    partitions = [("column", "", np.zeros(len(lat), dtype=int), [0, 1], valid_lat)]
    if vertical is not None:
        name, unit, values, edges = vertical
        layers = np.searchsorted(edges, values, side="right") - 1
        partitions.append((name, unit, layers, edges, valid_lat & (layers >= 0) & (layers < len(edges) - 1)))
    for coordinate, unit, layers, edges, valid in partitions:
        size = len(edges) - 1
        index = bands[valid] * size + layers[valid]
        values = (None, b[valid], a[valid], b[valid] ** 2, a[valid] ** 2)
        counts, *moments = (np.bincount(index, weights=w) for w in values)
        for cell in np.flatnonzero(counts):
            band, layer = divmod(cell, size)
            yield {**record, "coordinate": coordinate, "vertical_unit": unit,
                   "lat_lower": int(LATITUDE_EDGES[band]), "lat_upper": int(LATITUDE_EDGES[band + 1]),
                   "lower": edges[layer] if unit else "", "upper": edges[layer + 1] if unit else "",
                   "n": int(counts[cell]), **{k: float(m[cell]) for k, m in zip(STATISTICS[1:], moments)}}


def render_latitude(output, rows, cycles):
    from matplotlib.colors import LogNorm
    from matplotlib.dates import date2num

    write_csv(output / "latitude_statistics.csv", rows)
    figures = []
    with style() as plt:
        for (observer, variable, units, coordinate, vertical_unit), cells in grouped(
            rows, "observer", "variable", "units", "coordinate", "vertical_unit"
        ).items():
            is_time = coordinate == "column"
            if is_time:
                times = dates(cycles)
                centers = date2num(times)
                mid = (centers[1:] + centers[:-1]) / 2
                start = centers[0] - (mid[0] - centers[0] if len(mid) else .125)
                end = centers[-1] + (centers[-1] - mid[-1] if len(mid) else .125)
                x, y = np.r_[start, mid, end], LATITUDE_EDGES
                x_index = {cycle: i for i, cycle in enumerate(cycles)}
            else:
                x = LATITUDE_EDGES
                y = PRESSURE_EDGES if vertical_unit == "hPa" else HEIGHT_EDGES
            n, sb, sa = np.zeros((3, len(y) - 1, len(x) - 1))
            for cell in cells:
                band = np.searchsorted(LATITUDE_EDGES, cell["lat_lower"])
                i, j = (band, x_index[cell["cycle"]]) if is_time else (
                    np.searchsorted(y, cell["lower"]), band)
                n[i, j] += cell["n"]
                sb[i, j] += cell["ss_omb"]
                sa[i, j] += cell["ss_oma"]
            denominator = np.where(n > 0, n, np.nan)
            b, a = np.sqrt(sb / denominator), np.sqrt(sa / denominator)
            difference = a - b
            rmse_max = float(np.nanmax([a, b])) or 1
            delta_max = float(np.nanmax(np.abs(difference))) or 1
            fig, axes = plt.subplots(2, 2, sharex=True, sharey=True, figsize=(12, 7), layout="constrained")
            for ax, panel, title, cmap, limits, label in zip(
                axes.flat, (b, a, difference, denominator),
                ("RMSE O−B", "RMSE O−A", "RMSE O−A menos RMSE O−B", "Pares válidos"),
                ("viridis", "viridis", "RdBu_r", "cividis"),
                ({"vmin": 0, "vmax": rmse_max}, {"vmin": 0, "vmax": rmse_max},
                 {"vmin": -delta_max, "vmax": delta_max}, {"norm": LogNorm(1, max(2, n.max()))}),
                (units, units, units, "Observações"),
            ):
                artist = ax.pcolormesh(x, y, panel, cmap=cmap, **limits)
                ax.set_title(title)
                fig.colorbar(artist, ax=ax, label=label)
            if is_time:
                for ax in axes[-1]:
                    time_axis(ax, times)
            else:
                for ax in axes[-1]:
                    ax.set_xlabel("Latitude (°)")
                if vertical_unit == "hPa":
                    axes[0, 0].invert_yaxis()
            for ax in axes[:, 0]:
                ax.set_ylabel("Latitude (°)" if is_time else f"{coordinate} ({vertical_unit})")
            fig.suptitle(f"{observer} · {variable} · {cycles[0]} a {cycles[-1]}")
            stem = slug("latitude", coordinate, observer, variable)
            save(fig, output, stem)
            plt.close(fig)
            figures.append(f"{stem}.png")
    return figures
