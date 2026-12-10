"""Read-only O-B/O-A time-series figures for completed MPAS-JEDI campaigns.

Feedback is paired by observation and intersected QC, using the same numerical
contract as scientific_feedback.paired_feedback. This assesses observation fit,
not forecast skill, and never initiates PBS jobs.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
import re
import sys

import yaml

from .scientific_feedback import feedback_groups, paired_feedback

_CYCLE_ID = re.compile(r"^\d{8}T\d{6}Z$")
_FIELDS = ("cycle", "observer", "variable", "units", "n",
           "omb_bias", "oma_bias", "omb_rmse", "oma_rmse", "file")
_OBSERVERS = {
    "obsout_3dvar_sondes.nc4": "sondes",
    "obsout_3dvar_sfc.nc4": "superficie",
    "obsout_3dvar_gnssroref.nc4": "gnssro",
}


def _expected_cycles(root: Path) -> list[str]:
    campaign = root / "campaign.yaml"
    if not campaign.is_file():
        raise ValueError(f"Campaign not found: {campaign}")
    calendar = yaml.safe_load(campaign.read_text())["calendar"]
    start = datetime.strptime(calendar["start"], "%Y-%m-%dT%H:%M:%SZ")
    end = datetime.strptime(calendar["end"], "%Y-%m-%dT%H:%M:%SZ")
    match = re.fullmatch(r"PT([1-9][0-9]*)H", calendar["interval"])
    if not match:
        raise ValueError("Only positive whole-hour campaign cycles are supported")
    step = timedelta(hours=int(match[1]))
    if end < start or (end - start) % step:
        raise ValueError("Campaign calendar has an invalid end/interval")
    count = int((end - start) / step) + int(calendar.get("end_inclusive", True))
    if count < 1 or count > 10000:
        raise ValueError("Campaign must contain between 1 and 10000 cycles")
    return [(start + i * step).strftime("%Y%m%dT%H%M%SZ")
            for i in range(count)]


def _variables(path: Path, final_outer=None) -> list[str]:
    from netCDF4 import Dataset

    with Dataset(path) as ds:
        needed = feedback_groups(ds.groups, final_outer)
        if any(name not in ds.groups for name in needed):
            raise ValueError("Feedback missing one of the selected observation/HofX groups")
        candidates = set(ds.groups["ObsValue"].variables)
        for name in needed[1:]:
            candidates.intersection_update(ds.groups[name].variables)
        return sorted(candidates)


def collect(root: Path, wanted: set[str] | None = None, *, monitoring=False, monitoring_cycle=None, final_outer=None, through_cycle=None) -> dict:
    """Inspect files from known cycle directories; preserve absent/invalid evidence."""
    root = root.expanduser().resolve()
    cycles = _expected_cycles(root)
    truncated = False
    if through_cycle is not None:
        if through_cycle not in cycles:
            raise ValueError(f"Ciclo de corte {through_cycle} fora do calendário da campanha")
        truncated = through_cycle != cycles[-1]
        cycles = cycles[:cycles.index(through_cycle) + 1]
    synoptic = {}
    evidence = None
    if monitoring:
        from .campaign_evidence import collect_evidence
        from .synoptic_departures import accumulate
        evidence = collect_evidence(root, cycles, truncated=truncated)
        validated = {row["cycle"] for row in evidence["continuity"] if row["validated"]}
    rows = []
    qc, profiles, cases, latitude = [], [], [], []
    missing = []
    skipped = []
    provenance = []
    for cycle in cycles:
        folder = root / "work" / "jedi" / cycle / "Data" / "os"
        for name, observer in _OBSERVERS.items():
            path = folder / name
            if not path.is_file():
                missing.append({"cycle": cycle, "observer": observer, "path": str(path)})
                continue
            try:
                variables = _variables(path, final_outer)
            except (OSError, RuntimeError, ValueError) as error:
                skipped.append({"cycle": cycle, "observer": observer,
                                "path": str(path), "error": str(error)})
                continue
            if wanted is not None:
                variables = [v for v in variables if v in wanted]
            for variable in variables:
                try:
                    result = paired_feedback(path, variable, monitoring=monitoring, final_outer=final_outer)
                except (OSError, RuntimeError, ValueError) as error:
                    skipped.append({"cycle": cycle, "observer": observer,
                                    "variable": variable, "path": str(path),
                                    "error": str(error)})
                    continue
                provenance.append({"cycle": cycle, "observer": observer, "variable": variable,
                                   "analysis_group": result["analysis_group"],
                                   "qc_groups": result["qc_groups"]})
                if monitoring:
                    from .scientific_monitoring import latitude_rows, profile_rows
                    record = {"cycle": cycle, "observer": observer, "variable": variable}
                    qc.extend(record | item for item in result["qc_counts"])
                    if result["n"]:
                        record["units"] = result["units"]
                        profiles.extend(profile_rows(record, result))
                        latitude.extend(latitude_rows(record, result))
                        if cycle in validated:
                            accumulate(synoptic, record, result)
                        if cycle == monitoring_cycle:
                            cases.append(record | result)
                if not result["n"]:
                    continue
                rows.append({field: result[field] for field in (
                    "variable", "units", "n", "omb_bias", "oma_bias",
                    "omb_rmse", "oma_rmse") } | {
                        "cycle": cycle, "observer": observer, "file": str(path)
                    })
    return {"experiment": str(root), "cycles_expected": len(cycles),
            "cycles": cycles, "through_cycle": through_cycle, "truncated": truncated, "rows": rows, "missing": missing, "skipped": skipped,
            "method": "paired ObsValue-hofx0/final HofX; finite values; endpoint QC intersection 0",
            "feedback_groups": provenance,
            "interpretation": "observation fit only; not forecast skill",
            **({"monitoring": (qc, profiles, cases, monitoring_cycle, latitude),
                "evidence": evidence, "synoptic": synoptic} if monitoring else {})}


_OBS_LABELS = {
    "sondes": "Radiossondas", "superficie": "Superfície",
    "gnssro": "GNSS-RO",
}
_VAR_LABELS = {
    "airTemperature": "Temperatura do ar",
    "specificHumidity": "Umidade específica",
    "windEastward": "Vento zonal",
    "windNorthward": "Vento meridional",
    "stationPressure": "Pressão à superfície",
    "atmosphericRefractivity": "Refratividade atmosférica",
}


def _render_fit_summary(grouped, validated, output):
    from math import isfinite
    from statistics import mean
    from .plot_style import GRID, TEAL, style, save

    metrics = []
    for (observer, variable, units), rows in grouped.items():
        pairs = [(r["omb_rmse"], r["oma_rmse"]) for r in rows
                 if r["cycle"] in validated and isfinite(r["omb_rmse"]) and isfinite(r["oma_rmse"])]
        if not pairs:
            continue
        background, analysis = map(mean, zip(*pairs))
        if background > 0:
            name = _VAR_LABELS.get(variable, variable)
            label = _OBS_LABELS.get(observer, observer)
            metrics.append((100 * (1 - analysis / background), f"{name} ({label}, {units})", len(pairs)))
    if not metrics:
        return []
    values, labels, counts = zip(*sorted(metrics, reverse=True))
    title = "Ajuste da análise final às observações"
    if len(set(counts)) == 1:
        title += f" em {counts[0]} ciclos validados"
    with style() as plt:
        fig, ax = plt.subplots(figsize=(11, max(4, 1.8 + .5 * len(values))), layout="constrained")
        bars = ax.barh(labels, values, color=TEAL, height=.55)
        ax.bar_label(bars, labels=[f"{v:.1f}%".replace(".", ",") + f" · {n} ciclos"
                                   for v, n in zip(values, counts)], padding=5)
        ax.margins(x=.24)
        ax.invert_yaxis()
        ax.axvline(0, color=GRID)
        ax.set(title=title,
               xlabel="Redução da média dos RMSEs por ciclo de O−B para O−A (%)")
        save(fig, output, "observation_fit_summary")
        plt.close(fig)
    return ["observation_fit_summary.png"]


def render(report: dict, output: Path, *, spatial: dict | None = None,
           cost_cycle: str | None = None, analysis_increments: dict | None = None) -> list[str]:
    """Write CSV, JSON and one PNG per observer/variable with paired samples."""
    output.mkdir(parents=True, exist_ok=True)
    with (output / "paired_feedback.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=_FIELDS)
        writer.writeheader()
        writer.writerows(report["rows"])
    grouped = defaultdict(list)
    for row in report["rows"]:
        grouped[(row["observer"], row["variable"], row["units"])].append(row)
    generated = []
    if grouped:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError as error:
            raise RuntimeError(
                "matplotlib is required for PNG figures: pip install -e '.[plots]'"
            ) from error
        from .plot_style import BLUE, TEAL, GRID, MUTED, dates, heading, save, style, time_axis
        import numpy as np
        from matplotlib.ticker import MaxNLocator
        with style():
            for (observer, variable, units), rows in sorted(grouped.items()):
                rows.sort(key=lambda row: row["cycle"])
                times = dates([r["cycle"] for r in rows])
                b = np.asarray([r["omb_rmse"] for r in rows], dtype=float)
                a = np.asarray([r["oma_rmse"] for r in rows], dtype=float)
                bias_b = np.asarray([r["omb_bias"] for r in rows], dtype=float)
                bias_a = np.asarray([r["oma_bias"] for r in rows], dtype=float)
                count = np.asarray([r["n"] for r in rows], dtype=int)
                improved = int(np.count_nonzero(a <= b))
                mean_b, mean_a = float(b.mean()), float(a.mean())
                relative = 100 * (1 - mean_a / mean_b) if mean_b > 0 else float("nan")
                label = _OBS_LABELS.get(observer, observer)
                name = _VAR_LABELS.get(variable, variable)

                fig, axes = plt.subplots(3, 1, figsize=(12.2, 10.0), sharex=True,
                                         gridspec_kw={"height_ratios": [1.4, 1, .8]})
                fig.subplots_adjust(left=.09, right=.975, bottom=.1, top=.825, hspace=.16)
                heading(fig, f"Consistência observacional — {label}",
                        f"{name} • O−A ≤ O−B em {improved}/{len(rows)} ciclos"
                        f" • redução das médias de RMSE = {relative:.1f}%",
                        left=.09)
                axes[0].plot(times, b, color=BLUE, lw=2.2, marker="o", ms=5,
                             mfc="white", mew=1.7, label="O−B — background")
                axes[0].plot(times, a, color=TEAL, lw=2.2, marker="o", ms=5,
                             mfc="white", mew=1.7, label="O−A — análise")
                axes[0].fill_between(times, a, b, color=TEAL, alpha=.09,
                                     label="_nolegend_")
                axes[0].axhline(mean_b, color=BLUE, lw=1, ls="--", alpha=.55)
                axes[0].axhline(mean_a, color=TEAL, lw=1, ls="--", alpha=.55)
                axes[0].set_ylabel(f"RMSE ({units})")
                axes[0].legend(loc="upper right", frameon=False, ncol=2, fontsize=10)
                axes[0].text(.015, .045,
                             f"RMSE médio\nO−B   {mean_b:.4g}\nO−A   {mean_a:.4g}",
                             transform=axes[0].transAxes, va="bottom", color=MUTED,
                             bbox={"boxstyle": "round,pad=.45", "facecolor": "white",
                                   "edgecolor": GRID, "alpha": .96})

                axes[1].plot(times, bias_b, color=BLUE, lw=1.8, marker="o", ms=4,
                             mfc="white", label="O−B")
                axes[1].plot(times, bias_a, color=TEAL, lw=1.8, marker="o", ms=4,
                             mfc="white", label="O−A")
                axes[1].axhline(0, color=MUTED, lw=.85)
                axes[1].set_ylabel(f"Viés ({units})")
                axes[1].legend(loc="upper right", ncol=2, frameon=False)
                axes[2].plot(times, count, color=BLUE, lw=1.9, marker="o", ms=4,
                             mfc="white")
                axes[2].set_ylabel("Observações usadas\nem O−B e O−A")
                fig.text(.09, .022,
                         "Amostra comum ao background e à análise: valores válidos com QC = 0"
                         " em todos os grupos de controle usados.",
                         color=MUTED, fontsize=9)
                axes[2].yaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
                time_axis(axes[2], times)
                for axis in axes:
                    axis.grid(axis="y", color=GRID, alpha=.65, lw=.8)
                slug = re.sub(r"[^A-Za-z0-9_.-]+", "_",
                              f"{observer}_{variable}")
                save(fig, output, slug)
                plt.close(fig)
                generated.append(f"{slug}.png")
    from .campaign_evidence import collect_evidence, render_evidence
    evidence = report.get("evidence")
    if evidence is None:
        evidence = collect_evidence(Path(report["experiment"]), report["cycles"],
                                    truncated=report.get("truncated", False))
    generated.extend(render_evidence(evidence, output, cost_cycle=cost_cycle))
    if grouped:
        validated = {row["cycle"] for row in evidence["continuity"] if row["validated"]}
        generated.extend(_render_fit_summary(grouped, validated, output))
    summary = {key: val for key, val in report.items() if key not in ("rows", "monitoring", "evidence", "synoptic")}
    if "monitoring" in report:
        from .scientific_monitoring import render_latitude, render_monitoring
        qc, profiles, cases, selected, latitude = report["monitoring"]
        outputs = render_monitoring(output / "monitoring", qc, profiles, evidence, selected, cases)
        outputs.extend(render_latitude(output / "monitoring", latitude, report["cycles"]))
        generated.extend(f"monitoring/{name}" for name in outputs)
        from .report_observations import render_report_observations
        figures = render_report_observations(output / "monitoring" / "report", report["rows"],
                                             qc, report["feedback_groups"], report["cycles"])
        generated.extend(f"monitoring/report/{name}" for name in figures)
        from .synoptic_departures import render_synoptic
        maps = render_synoptic(output / "monitoring" / "synoptic", report.get("synoptic", {}))
        generated.extend(f"monitoring/synoptic/{name}" for name in maps)
        summary["monitoring"] = {"qc_records": len(qc), "profile_records": len(profiles),
                                 "latitude_records": len(latitude), "detail_cycle": selected, "detail_records": len(cases)}
    by_outer = {}
    for row in evidence["convergence"]:
        by_outer.setdefault(row["outer_loop"], []).append(row)
    cost_cycles = {row["cycle"] for row in evidence["convergence"]}
    nonmonotonic = {row["cycle"] for row in evidence["convergence"] if not row["monotonic"]}
    summary["operational_and_variational"] = {
        "campaign_complete": evidence["campaign_complete"],
        "workflow": evidence["workflow"],
        "cycles_with_cost": len(cost_cycles),
        "cycles_monotonic": len(cost_cycles - nonmonotonic),
        "outer_loops": [
            {"outer_loop": outer, "cycles": len(rows),
             "mean_J_reduction_percent": sum(r["reduction_percent"] for r in rows) / len(rows)}
            for outer, rows in sorted(by_outer.items())
        ],
        "mean_J_reduction_percent": (
            sum(row["reduction_percent"] for row in evidence["convergence"])
            / len(evidence["convergence"]) if len(by_outer) == 1 else None),
        "gaps": evidence["gaps"],
    }
    if spatial is not None:
        from .spatial_plots import render_increments

        spatial_dir = output / "spatial"
        maps, statistics = render_increments(**spatial, output=spatial_dir)
        generated.extend(f"spatial/{name}" for name in maps)
        summary["spatial_increments"] = {
            "cycle_utc": spatial["cycle"],
            "pressure_hpa": spatial["levels_hpa"],
            "figures": [f"spatial/{name}" for name in maps],
            "statistics": f"spatial/{statistics}",
        }
    if analysis_increments is not None:
        from .spatial_plots import render_campaign_increments

        cycles = [row["cycle"] for row in evidence["continuity"] if row["validated"]]
        products = render_campaign_increments(Path(report["experiment"]), cycles,
                                               output=output / "analysis_increments",
                                               **analysis_increments)
        products["figures"] = [f"analysis_increments/{name}" for name in products["figures"]]
        generated.extend(products["figures"])
        summary["analysis_increments"] = products
    summary["figures"] = generated
    summary["paired_records"] = len(report["rows"])
    (output / "manifest.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    )
    op = summary["operational_and_variational"]
    cost_coverage = op["cycles_with_cost"]
    mean = op["mean_J_reduction_percent"]
    mean_text = f"{mean:.2f}%" if mean is not None else "indisponível"
    lines = [
        "# Diagnóstico MONAN-JEDI — campanha",
        "",
        f"- Ciclos esperados: {report['cycles_expected']}",
        f"- Continuidade operacional comprovada: {'sim' if op['campaign_complete'] else 'não'}",
        f"- Ciclos com função custo legível: {cost_coverage}/{report['cycles_expected']}",
        f"- Ciclos com J monotonicamente não crescente: {op['cycles_monotonic']}/{cost_coverage}",
        f"- Redução média da função custo: {mean_text}",
        f"- Estatísticas O–B/O–A por ciclo/variável: {len(report['rows'])}",
        f"- Arquivos observacionais ausentes: {len(report['missing'])}",
        f"- Variáveis observacionais ignoradas: {len(report['skipped'])}",
        f"- Lacunas operacionais/variacionais: {len(op['gaps'])}",
        "",
        "As estatísticas O–B/O–A referem-se às observações assimiladas e não à verificação independente.",
        "Convergência do minimizador e conclusão operacional não demonstram habilidade preditiva.",
        "As lacunas completas e referências aos arquivos estão em manifest.json.",
        "",
        "## Figuras",
        "",
    ]
    if len(by_outer) > 1:
        lines[9:9] = [
            f"- Outer {row['outer_loop']}: {row['cycles']} ciclos, redução média de J "
            f"{row['mean_J_reduction_percent']:.2f}%"
            for row in op["outer_loops"]
        ]
    lines.extend(f"- {name}" for name in generated)
    if spatial is not None:
        csv_link = summary["spatial_increments"]["statistics"]
        lines.extend(["", f"[Estatísticas de incrementos espaciais]({csv_link})"])
    (output / "report.md").write_text("\n".join(lines) + "\n")
    return generated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="experiment plots",
                                     description="Scientific O-B/O-A plots; read-only inputs, no PBS")
    parser.add_argument("experiment", nargs="?", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--variables", default=None,
                        help="Comma-separated IODA variable names; default: all compatible")
    reference = parser.add_mutually_exclusive_group()
    reference.add_argument("--spatial-reference", type=Path, metavar="CASE",
                           help="Compare two experiments on the same mesh")
    parser.add_argument("--spatial-mesh", type=Path, help="Shared native mesh NetCDF")
    parser.add_argument("--spatial-labels", nargs=2, metavar=("REFERENCE", "EXPERIMENT"))
    reference.add_argument("--spatial-reference-240", type=Path, metavar="CASE",
                        help="Compare the current 60 km case to this 240 km case")
    parser.add_argument("--monitoring", action="store_true", help="Generate QC, vertical profiles and residual monitoring")
    parser.add_argument("--through-cycle", help="Include cycles through this UTC cycle (YYYYMMDDTHHMMSSZ)")
    parser.add_argument("--monitoring-cycle", help="UTC cycle YYYYMMDDTHHMMSSZ for departure maps and histograms")
    parser.add_argument("--final-outer", type=int, help="Require this final HofX index in every feedback file")
    parser.add_argument("--cost-cycle", help="UTC cycle YYYYMMDDTHHMMSSZ for detailed cost figures")
    parser.add_argument("--analysis-increments", action="store_true",
                        help="Map A−B and its temporal variance by UTC hour")
    parser.add_argument("--spatial-cycle", help="UTC cycle YYYYMMDDTHHMMSSZ; default: first analysis")
    parser.add_argument("--spatial-levels", nargs="+", type=int, metavar="HPA")
    parser.add_argument("--mesh-240", type=Path, help="Native 240 km mesh NetCDF")
    parser.add_argument("--mesh-60", type=Path, help="Native 60 km mesh NetCDF")
    args = parser.parse_args(argv)
    if args.spatial_reference is not None and (args.mesh_240 or args.mesh_60):
        parser.error("Use --spatial-mesh with --spatial-reference")
    if args.spatial_reference is None and (args.spatial_labels or (args.spatial_mesh and not args.analysis_increments)):
        parser.error("--spatial-mesh and --spatial-labels require --spatial-reference")
    if not args.analysis_increments and args.spatial_reference is None and args.spatial_reference_240 is None and any(
            value is not None for value in
            (args.spatial_cycle, args.spatial_levels, args.mesh_240, args.mesh_60)):
        parser.error("Spatial options require a spatial reference")
    root = args.experiment.expanduser().resolve()
    destination = args.output or root / "diagnostics" / "figures"
    wanted = ({s.strip() for s in args.variables.split(",") if s.strip()}
              if args.variables else None)
    try:
        report = collect(root, wanted, monitoring=bool(args.monitoring or args.monitoring_cycle),
                         monitoring_cycle=args.monitoring_cycle, final_outer=args.final_outer,
                         through_cycle=args.through_cycle)
        if args.final_outer is not None and any(
            "Expected final hofx" in row["error"] for row in report["skipped"]
        ):
            raise ValueError("Feedback with unexpected final HofX: " + "; ".join(
                f'{row["path"]}: {row["error"]}' for row in report["skipped"]
                if "Expected final hofx" in row["error"]))
        if args.monitoring_cycle and args.monitoring_cycle not in report["cycles"]:
            raise ValueError(f"Ciclo de monitoramento {args.monitoring_cycle} fora da campanha")
        if args.cost_cycle is not None and args.cost_cycle not in report["cycles"]:
            raise ValueError(f"Ciclo de função custo {args.cost_cycle} fora do calendário da campanha")
        spatial = None
        if args.spatial_reference is not None or args.spatial_reference_240 is not None:
            cycle = args.spatial_cycle or report["cycles"][0]
            if cycle not in report["cycles"]:
                raise ValueError(f"Ciclo espacial {cycle} fora do calendário da campanha")
            reference_case = args.spatial_reference or args.spatial_reference_240
            spatial = {
                "case_240": (reference_case.expanduser().resolve(), args.spatial_mesh or args.mesh_240),
                "case_60": (root, args.spatial_mesh or args.mesh_60), "cycle": cycle,
                "levels_hpa": args.spatial_levels or [850, 500],
            }
            if args.spatial_reference is not None:
                spatial.update(shared_mesh=True, labels=args.spatial_labels)
        options = {}
        if args.analysis_increments:
            options["analysis_increments"] = {
                "selected": args.spatial_cycle,
                "levels_hpa": args.spatial_levels or [850, 500],
                "mesh": args.spatial_mesh or args.mesh_60,
            }
        figures = render(report, destination, spatial=spatial, cost_cycle=args.cost_cycle, **options)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        print(f"[ERRO] Não foi possível gerar figuras: {error}", file=sys.stderr)
        return 2
    print(f"[INFO] Ciclos esperados: {report['cycles_expected']}")
    print(f"[INFO] Séries por ciclo/observador/variável: {len(report['rows'])}")
    print(f"[INFO] Arquivos ausentes: {len(report['missing'])}; "
          f"variáveis/arquivos ignorados: {len(report['skipped'])}")
    print(f"[INFO] CSV e manifesto: {destination}")
    op = json.loads((destination / "manifest.json").read_text())["operational_and_variational"]
    print(f"[INFO] Convergência J: {op['cycles_with_cost']}/{report['cycles_expected']} ciclos; "
          f"continuidade validada: {op['campaign_complete']}")
    if not figures:
        print("[AVISO] Nenhuma figura gerada: feedback O-B/O-A utilizável não encontrado. "
              "Consulte manifest.json para lacunas e erros.", file=sys.stderr)
        return 2
    print(f"[OK] {len(figures)} figura(s) PNG gerada(s) em {destination}")
    print("[NOTA] O-B/O-A mede ajuste às observações, não habilidade de previsão.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
