"""Gridded moments of paired observation departures by UTC cycle hour."""
import json
from pathlib import Path

import numpy as np

from .plot_style import save, style
from .scientific_monitoring import slug, vertical_coordinate

LON = np.linspace(-180, 180, 73)
LAT = np.linspace(-90, 90, 37)
SHAPE = (len(LAT) - 1, len(LON) - 1)


def accumulate(totals, record, result):
    coords = result["coordinates"]
    if not {"latitude", "longitude"} <= coords.keys():
        return
    lat, lon = (coords[name][0] for name in ("latitude", "longitude"))
    valid = np.isfinite(lat) & (abs(lat) <= 90) & np.isfinite(lon) & (abs(lon) <= 360)
    ix = np.searchsorted(LON, (lon[valid] + 180) % 360 - 180, side="right") - 1
    iy = np.minimum(np.searchsorted(LAT, lat[valid], side="right") - 1, SHAPE[0] - 1)
    cell = iy * SHAPE[1] + ix
    observer = record["observer"]
    vertical = vertical_coordinate(observer, coords)
    if vertical is None:
        label = "superfície" if observer == "superficie" else "coluna sem divisão vertical"
        layers = [(label, np.ones(cell.size, dtype=bool))]
    else:
        name, units, values, edges = vertical
        values = values[valid]
        layers = [(f"{name} {lo}–{hi} {units}", (values >= lo) & (values < hi))
                  for lo, hi in zip(edges, edges[1:])]
    b, a = (np.asarray(result[name][valid], dtype=np.float64) for name in ("omb", "oma"))
    hour = record["cycle"][9:11]
    for layer, mask in layers:
        if not mask.any():
            continue
        key = (observer, record["variable"], record["units"], hour, layer)
        if key not in totals:
            totals[key] = np.zeros((5, *SHAPE))
        x, y = b[mask], a[mask]
        for field, weights in zip(totals[key], (None, x, y, x*x, y*y)):
            field += np.bincount(cell[mask], weights=weights, minlength=np.prod(SHAPE)).reshape(SHAPE)


def render_synoptic(output, totals):
    if not totals:
        return []
    from matplotlib.collections import LineCollection
    from matplotlib.colors import LogNorm

    output.mkdir(parents=True, exist_ok=True)
    coast = json.loads((Path(__file__).with_name("data") /
                        "ne_110m_coastline.json").read_text(encoding="utf-8"))["lines"]
    period = {}
    for (observer, variable, units, _, layer), moments in totals.items():
        key = (observer, variable, units, "período completo", layer)
        if key not in period:
            period[key] = np.zeros_like(moments)
        period[key] += moments
    figures = []
    with style() as plt:
        for (observer, variable, units, hour, layer), moments in sorted((totals | period).items()):
            n, b, a, bb, aa = moments
            denominator = np.where(n > 0, n, np.nan)
            mean = np.stack((b, a)) / denominator
            variance = np.where(n >= 2, np.maximum(np.stack((bb, aa)) / denominator - mean**2, 0), np.nan)
            mean_limit = max(float(np.max(abs(mean[np.isfinite(mean)]))), np.finfo(float).eps)
            var_limit = max(float(np.nanmax(variance)) if (n >= 2).any() else 0, np.finfo(float).eps)
            fig, axes = plt.subplots(2, 3, figsize=(14, 6.5), layout="constrained")
            for row, fields, cmap, lo, hi, label in (
                (0, mean, "RdBu_r", -mean_limit, mean_limit, f"Média ({units})"),
                (1, variance, "viridis", 0, var_limit, f"Variância ({units})²"),
            ):
                for ax, values, departure in zip(axes[row, :2], fields, ("O−B", "O−A")):
                    art = ax.pcolormesh(LON, LAT, values, cmap=cmap, vmin=lo, vmax=hi)
                    ax.set_title(departure)
                fig.colorbar(art, ax=list(axes[row, :2]), label=label, orientation="horizontal", shrink=.75)
            axes[1, 2].remove()
            count = axes[0, 2].pcolormesh(LON, LAT, np.where(n > 0, n, np.nan), cmap="cividis",
                                         norm=LogNorm(vmin=1, vmax=max(2, n.max())))
            axes[0, 2].set_title("Pares válidos")
            fig.colorbar(count, ax=axes[0, 2], orientation="horizontal", shrink=.75)
            for ax in (*axes[:, :2].flat, axes[0, 2]):
                ax.add_collection(LineCollection(coast, colors="0.35", linewidths=.35))
                ax.set(xlim=(-180, 180), ylim=(-90, 90), aspect="equal")
            interval = f"{hour} UTC" if hour.isdigit() else hour
            fig.suptitle(f"{observer} · {variable} · {layer} · {interval}")
            stem = slug("synoptic_departures", observer, variable, units, hour, layer)
            save(fig, output, stem)
            plt.close(fig)
            figures.append(f"{stem}.png")
    return figures
