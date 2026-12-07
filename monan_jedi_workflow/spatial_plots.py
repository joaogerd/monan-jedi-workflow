#!/usr/bin/env python3
"""Compare native-mesh MPAS-JEDI analysis increments on pressure surfaces."""

import csv
import json
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from netCDF4 import Dataset
import numpy as np


INK = "#172033"
MUTED = "#626e7e"
GRID = "#d8dee6"
COAST = "#555f6d"
INCREMENT_COLORS = LinearSegmentedColormap.from_list(
    "mpas_increment", ["#355f8d", "#a8bfd5", "#f7f9fa", "#92cfc1", "#159d82"]
)

FIELDS = (
    ("theta", "Temperatura", "K"),
    ("uReconstructZonal", "Vento zonal", "m/s"),
    ("uReconstructMeridional", "Vento meridional", "m/s"),
)


def read_field(ds, name, dimensions, index):
    var = ds[name]
    dims = var.dimensions
    key = tuple(index if dim == "Time" else slice(None) for dim in dims)
    remaining = tuple(dim for dim in dims if dim != "Time")
    if len(remaining) != len(dimensions) or set(remaining) != set(dimensions):
        raise ValueError(f"{name}: dimensões inesperadas {dims}")
    order = tuple(remaining.index(dim) for dim in dimensions)
    return np.ma.asarray(var[key], dtype=float).filled(np.nan).transpose(order)


def time_index(ds, stamp):
    records = ds["xtime"][:]
    for index, record in enumerate(records):
        value = record if isinstance(record, (str, bytes)) else record.tobytes()
        if isinstance(value, bytes):
            value = value.decode("ascii")
        if value.strip(" \x00").replace("T", "_") == stamp.replace(".", ":"):
            return index
    raise ValueError(f"{ds.filepath()}: xtime esperado {stamp} não encontrado")


def on_pressure_levels(pressure, field, levels):
    """Interpolate in log pressure between valid, adjacent native levels."""
    lower, upper = pressure[:, :-1], pressure[:, 1:]
    valid = np.isfinite(lower) & np.isfinite(upper) & (lower > upper) & (upper > 0)
    valid &= np.isfinite(field[:, :-1]) & np.isfinite(field[:, 1:])
    results = []
    for target in levels:
        crossing = valid & (lower >= target) & (upper <= target)
        cells = np.flatnonzero(crossing.any(axis=1))
        idx = crossing[cells].argmax(axis=1)
        log_lower = np.log(lower[cells, idx])
        weight = (np.log(target) - log_lower) / (np.log(upper[cells, idx]) - log_lower)
        left, right = field[cells, idx], field[cells, idx + 1]
        result = np.full(len(pressure), np.nan)
        result[cells] = left + weight * (right - left)
        results.append(result)
    return np.array(results)


def read_geometry(ds, index=0):
    dims = ("nCells",)
    coordinates = None
    if {"latCell", "lonCell"} <= ds.variables.keys():
        lat = read_field(ds, "latCell", dims, index)
        lon = read_field(ds, "lonCell", dims, index)
        if not (np.isfinite(lat).all() and np.isfinite(lon).all()
                and np.max(np.abs(lat)) <= np.pi / 2 + 1e-6
                and np.max(np.abs(lon)) <= 2 * np.pi + 1e-6):
            raise ValueError("coordenadas de célula MPAS inválidas em radianos")
        coordinates = lat, lon
    ids = read_field(ds, "indexToCellID", dims, index) if "indexToCellID" in ds.variables else None
    return coordinates, ids


def read_state(path, stamp, levels):
    try:
        with Dataset(path) as ds:
            index = time_index(ds, stamp)
            geometry = read_geometry(ds, index)
            dims = ("nCells", "nVertLevels")
            pressure = (read_field(ds, "pressure_base", dims, index)
                        + read_field(ds, "pressure_p", dims, index))
            result = []
            for name, _, _ in FIELDS:
                values = on_pressure_levels(pressure, read_field(ds, name, dims, index), levels)
                if name == "theta":
                    values *= (levels[:, None] / 100000.0) ** (287.05 / 1004.0)
                result.append(values)
            return geometry, np.array(result)
    except (IndexError, KeyError, OSError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error


def increments(case, cycle, stamp, levels, mesh=None):
    background = case / "work" / "background" / cycle / "state.nc"
    analysis = case / "work" / "jedi" / cycle / "Data" / "states" / f"mpas.3dfgat.{stamp}.nc"
    geometry_b, before = read_state(background, stamp, levels)
    geometry_a, after = read_state(analysis, stamp, levels)
    sources = [(background, *geometry_b), (analysis, *geometry_a)]
    if mesh is not None:
        with Dataset(mesh) as ds:
            sources.append((mesh, *read_geometry(ds)))
    coordinates = [(path, coords) for path, coords, _ in sources if coords is not None]
    if not coordinates:
        raise ValueError(f"{case}: latCell/lonCell ausentes. Informe o NetCDF da malha do experimento.")
    reference, (lat, lon) = coordinates[0]
    if before.shape != after.shape or len(lat) != before.shape[-1]:
        raise ValueError(f"{case}: dimensões incompatíveis entre A, B e a malha")
    for path, (other_lat, other_lon) in coordinates[1:]:
        if not (np.array_equal(lat, other_lat) and np.array_equal(lon, other_lon)):
            raise ValueError(f"Coordenadas ou ordem das células diferem: {reference} e {path}")
    identifiers = [(path, ids) for path, _, ids in sources if ids is not None]
    for path, ids in identifiers:
        if len(ids) != len(lat) or not np.array_equal(ids, identifiers[0][1]):
            raise ValueError(f"Identificadores ou ordem das células incompatíveis: {path}")
    for path, coords, ids in sources[:2]:
        if coords is None and (ids is None or not any(
                candidate == reference and ref_ids is not None for candidate, ref_ids in identifiers)):
            print(f"[AVISO] {path}: ordem das células assumida a partir da malha {reference}.")
    return (np.degrees(lon) + 180) % 360 - 180, np.degrees(lat), after - before


def common_limit(samples):
    """Weighted empirical P98, with half of the total weight on each mesh."""
    absolute = [np.abs(values[np.isfinite(values)]) for values in samples]
    if any(values.size == 0 for values in absolute):
        raise ValueError("A escala comum requer valores válidos nas duas malhas")
    combined = np.concatenate(absolute)
    weights = np.concatenate([np.full(values.size, 0.5 / values.size) for values in absolute])
    order = np.argsort(combined)
    index = np.searchsorted(np.cumsum(weights[order]), 0.98)
    limit = float(combined[order[index]])
    return limit or float(combined.max()) or 0.01


def plot_pair(states, level_index, hpa, when, output, coastlines, resolutions, labels, prefix):
    subplot_kw, scatter_kw = {}, {}
    coast_segments = []
    if coastlines:
        coastline_path = Path(__file__).resolve().parent / "data" / "ne_110m_coastline.json"
        coast_segments = json.loads(coastline_path.read_text(encoding="utf-8"))["lines"]
        try:
            import cartopy.crs as ccrs
        except ModuleNotFoundError as error:
            if error.name != "cartopy":
                raise
        else:
            subplot_kw["projection"] = ccrs.Robinson()
            scatter_kw["transform"] = ccrs.PlateCarree()
    fig, grid = plt.subplots(3, 2, figsize=(12.2, 10), layout="constrained",
                             subplot_kw=subplot_kw)
    fig.get_layout_engine().set(rect=(.02, .02, .96, .88))
    fig.suptitle(f"Incrementos de análise MPAS-JEDI — {hpa} hPa",
                 x=.055, y=.982, ha="left", fontsize=17, fontweight="bold", color=INK)
    fig.text(.055, .945,
             f"{when:%d/%m/%Y %H:%M} UTC · A−B nas malhas nativas · escala comum pelo P98",
             fontsize=10.5, color=MUTED)
    statistics = []
    for row, (_, label, unit) in enumerate(FIELDS):
        samples = [delta[row, level_index] for _, _, delta in states]
        if not all(np.isfinite(x).any() for x in samples):
            raise ValueError(f"Sem valores válidos nas duas malhas para {label} em {hpa} hPa")
        limit = common_limit(samples)
        below = any(np.any(values < -limit) for values in samples)
        above = any(np.any(values > limit) for values in samples)
        extend = "both" if below and above else "min" if below else "max" if above else "neither"
        for col, ((lon, lat, _), values, resolution, case_label) in enumerate(
                zip(states, samples, resolutions, labels)):
            axis = grid[row, col]
            if subplot_kw:
                axis.set_global()
                axis.gridlines(xlocs=np.arange(-180, 180, 60), ylocs=np.arange(-60, 90, 30),
                               linewidth=.4, color=GRID, zorder=2)
                axis.spines["geo"].set_edgecolor(GRID)
            else:
                axis.set(xlim=(-180, 180), ylim=(-90, 90), aspect="equal",
                         xticks=np.arange(-180, 181, 60), yticks=np.arange(-90, 91, 30))
                axis.grid(linewidth=.4, color=GRID, zorder=2)
                for side in ("top", "right"):
                    axis.spines[side].set_visible(False)
                for side in ("left", "bottom"):
                    axis.spines[side].set_color(GRID)
                axis.tick_params(colors=MUTED, labelsize=8)
            if coast_segments:
                axis.add_collection(LineCollection(coast_segments, colors=COAST,
                                                   linewidths=.48, zorder=3, **scatter_kw))
            mask = np.isfinite(values)
            artist = axis.scatter(lon[mask], lat[mask], c=values[mask], cmap=INCREMENT_COLORS,
                                  vmin=-limit, vmax=limit, s=34000 / len(lat),
                                  linewidths=0, rasterized=True, **scatter_kw)
            axis.set_title(f"{label} · {case_label}", color=INK, fontsize=11)
            absolute = np.abs(values[mask])
            statistics.append({
                "cycle_utc": when.strftime("%Y%m%dT%H%M%SZ"),
                "pressure_hpa": hpa, "variable": FIELDS[row][0], "units": unit,
                **({"case": case_label} if resolutions[0] == resolutions[1] else {}),
                "resolution_km": resolution, "valid_cells": absolute.size,
                "rms": float(np.sqrt(np.mean(absolute ** 2))),
                "p98_abs": float(np.percentile(absolute, 98)),
                "max_abs": float(absolute.max()), "color_limit_abs": limit,
                "cells_outside_color_scale": int(np.count_nonzero(absolute > limit)),
            })
        fig.colorbar(artist, ax=grid[row, :].tolist(), orientation="horizontal",
                     shrink=.55, aspect=36, pad=.015, label=f"Incremento ({unit})",
                     extend=extend)
    stem = output / f"{prefix}_{hpa}hPa_{when:%Y%m%dT%H%M%SZ}"
    for suffix in (".png", ".pdf", ".svg"):
        fig.savefig(stem.with_suffix(suffix), dpi=200)
    plt.close(fig)
    return statistics


def render_increments(case_240, case_60, cycle, levels_hpa, output, *, coastlines=True, shared_mesh=False, labels=None):
    """Render the selected analysis cycle and return PNG names and the CSV name."""
    when = datetime.strptime(cycle, "%Y%m%dT%H%M%SZ")
    if not levels_hpa or any(not 0 < hpa <= 1100 for hpa in levels_hpa):
        raise ValueError("Níveis devem estar entre 1 e 1100 hPa")
    levels = np.array(levels_hpa) * 100.0
    stamp = when.strftime("%Y-%m-%d_%H.%M.%S")
    states = [increments(case, cycle, stamp, levels, mesh)
              for case, mesh in (case_240, case_60)]
    if shared_mesh:
        if any(not np.array_equal(a, b) for a, b in zip(states[0][:2], states[1][:2])):
            raise ValueError("As coordenadas das duas rodadas precisam coincidir")
        resolutions = (60, 60) if len(states[0][0]) == 163842 else ("", "")
        prefix = "incrementos_mesma_malha"
        labels = labels or ("Referência", "Experimento")
    else:
        resolutions = (240, 60)
        prefix = "incrementos_240_60km"
        labels = ("240 km", "60 km")
    if not shared_mesh:
        for (lon, _, _), cells in zip(states, (10242, 163842)):
            if len(lon) != cells:
                raise ValueError(f"Esperadas {cells} células, encontradas {len(lon)}")
    output.mkdir(parents=True, exist_ok=True)
    statistics = []
    figures = []
    for index, hpa in enumerate(levels_hpa):
        statistics.extend(plot_pair(states, index, hpa, when, output, coastlines, resolutions, labels, prefix))
        figures.append(f"{prefix}_{hpa}hPa_{cycle}.png")
    csv_path = output / f"{prefix}_{cycle}_estatisticas.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(statistics[0]))
        writer.writeheader()
        writer.writerows(statistics)
    return figures, csv_path.name


def render_campaign_increments(case, cycles, selected, levels_hpa, output, mesh=None):
    """Render A−B and population variance across cycles at each UTC hour."""
    from .plot_style import save, style

    if not levels_hpa or any(not 0 < hpa <= 1100 for hpa in levels_hpa):
        raise ValueError("Níveis devem estar entre 1 e 1100 hPa")
    if not cycles or (selected is not None and selected not in cycles):
        raise ValueError("O mapa de incremento requer um ciclo validado no recorte")
    selected = selected or cycles[-1]
    levels = np.asarray(levels_hpa) * 100.0
    coast = json.loads((Path(__file__).parent / "data" /
                        "ne_110m_coastline.json").read_text(encoding="utf-8"))["lines"]
    moments = {}
    counts = {}
    figures = []
    geometry = None

    def draw(field, title, stem, variance=False):
        for index, hpa in enumerate(levels_hpa):
            fig, axes = plt.subplots(1, len(FIELDS), figsize=(14, 4), layout="constrained")
            for ax, values, (_, name, unit) in zip(axes, field[:, index], FIELDS):
                mask = np.isfinite(values)
                lon, lat = geometry
                if mask.any():
                    limit = float(np.max(np.abs(values[mask]))) or .01
                    scatter = ax.scatter(lon[mask], lat[mask], c=values[mask], s=3,
                                         cmap="viridis" if variance else INCREMENT_COLORS,
                                         vmin=0 if variance else -limit, vmax=limit,
                                         rasterized=True)
                    fig.colorbar(scatter, ax=ax, orientation="horizontal",
                                 label=f"({unit})²" if variance else unit)
                else:
                    ax.text(.5, .5, "Sem dados suficientes", ha="center", transform=ax.transAxes)
                ax.add_collection(LineCollection(coast, colors=COAST, linewidths=.35))
                ax.set(xlim=(-180, 180), ylim=(-90, 90), aspect="equal", title=name)
            fig.suptitle(f"{title} · {hpa} hPa")
            filename = f"{stem}_{hpa}hPa"
            save(fig, output, filename)
            plt.close(fig)
            figures.append(f"{filename}.png")

    with style():
        for cycle in cycles:
            when = datetime.strptime(cycle, "%Y%m%dT%H%M%SZ")
            lon, lat, values = increments(case, cycle, when.strftime("%Y-%m-%d_%H.%M.%S"),
                                           levels, mesh)
            if geometry is None:
                geometry = (lon, lat)
            elif not all(np.array_equal(a, b) for a, b in zip(geometry, (lon, lat))):
                raise ValueError(f"{cycle}: coordenadas ou ordem das células mudaram na campanha")
            hour = when.strftime("%H")
            if hour not in moments:
                moments[hour] = (np.zeros_like(values, dtype=np.int32), np.zeros_like(values),
                                 np.zeros_like(values))
            n, mean, m2 = moments[hour]
            valid = np.isfinite(values)
            n[valid] += 1
            delta = values[valid] - mean[valid]
            mean[valid] += delta / n[valid]
            m2[valid] += delta * (values[valid] - mean[valid])
            counts[hour] = counts.get(hour, 0) + 1
            if cycle == selected:
                draw(values, f"Incremento de análise A−B · {when:%d/%m/%Y %H} UTC",
                     f"incremento_{cycle}")
        for hour, (n, mean, m2) in sorted(moments.items()):
            if not (n >= 2).any():
                continue
            variance = np.divide(np.maximum(m2, 0), n, out=np.full_like(mean, np.nan), where=n >= 2)
            draw(variance, f"Variância temporal de A−B · {hour} UTC · {counts[hour]} ciclos",
                 f"variancia_incremento_{hour}UTC", variance=True)
    return {"cycle_utc": selected, "cycles_by_hour": counts, "pressure_hpa": levels_hpa,
            "figures": figures}
