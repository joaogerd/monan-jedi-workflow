"""Paired O-B/O-A diagnostic for the captured September 2025 IODA contract.

This diagnostic measures fit to assimilated observations, not forecast skill.
Run explicitly with ``python -m monan_jedi_workflow.diagnostics.scientific_feedback FILE``.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
from netCDF4 import Dataset


def finite(array):
    values = array.filled(np.nan)
    return np.isfinite(values) & (np.abs(values) < 1e30)


def feedback_groups(groups, final_outer=None):
    indices = sorted(int(match[1]) for name in groups
                     if (match := re.fullmatch(r"hofx(0|[1-9]\d*)", name)))
    if "hofx0" not in groups or not indices or indices[-1] == 0:
        raise ValueError(f"Missing background or analysis HofX: {indices}")
    if final_outer is not None and indices[-1] != final_outer:
        raise ValueError(f"Expected final hofx{final_outer}; found indices {indices}")
    return "ObsValue", "hofx0", f"hofx{indices[-1]}"


def paired_feedback(path: str | Path, variable: str, *, monitoring: bool = False,
                    final_outer: int | None = None) -> dict:
    with Dataset(path) as ds:
        groups = feedback_groups(ds.groups, final_outer)
        arrays = []
        units = []
        dimensions = []
        for group in groups:
            if group not in ds.groups or variable not in ds[group].variables:
                raise ValueError(f'Missing {group}/{variable}')
            var = ds[group][variable]
            arrays.append(np.ma.asarray(var[:], dtype=np.float64))
            units.append(getattr(var, 'units', None))
            dimensions.append(var.dimensions)
        # IODA/JEDI obsout often stores units on ObsValue only; HofX
        # variables share the observed quantity but may omit the attribute.
        # Never interpret an explicitly different unit as compatible.
        if not isinstance(units[0], str) or not units[0].strip():
            raise ValueError(f'Missing ObsValue units: {units}')
        if any(unit is not None and unit != units[0] for unit in units[1:]):
            raise ValueError(f'Inconsistent explicit units: {units}')
        shape = arrays[0].shape
        if any(a.shape != shape for a in arrays) or any(d != dimensions[0] for d in dimensions):
            raise ValueError('Feedback dimensions/shapes differ')
        qcs = ["EffectiveQC0", f"EffectiveQC{groups[-1][4:]}"]
        if not any(re.fullmatch(r"EffectiveQC\d+", name) for name in ds.groups):
            qcs = ["EffectiveQC"]
        if groups[-1] == "hofx1" and final_outer is None:
            qcs = [name for name in qcs if name in ds.groups] or ["EffectiveQC"]
        if missing := [name for name in qcs if name not in ds.groups]:
            raise ValueError(f"Missing QC endpoint groups: {missing}")
        valid = np.ones(shape, dtype=bool)
        for array in arrays:
            valid &= finite(array)
        counts = []
        observed_valid = finite(arrays[0])
        for name in qcs:
            if variable not in ds[name].variables:
                raise ValueError(f'Missing QC variable {name}/{variable}')
            var = ds[name][variable]
            qc = np.ma.asarray(var[:])
            if qc.shape != shape or var.dimensions != dimensions[0]:
                raise ValueError(f'QC dimensions/shapes differ: {name}')
            if monitoring:
                known = ~np.ma.getmaskarray(qc) & np.isfinite(qc.data) & (np.abs(qc.data) < 1e9)
                codes, sizes = np.unique(qc.data[observed_valid & known], return_counts=True)
                counts.extend({"group": name, "code": int(code), "n": int(n),
                               "available": int(observed_valid.sum())}
                              for code, n in zip(codes, sizes))
                counts.append({"group": name, "code": "missing",
                               "n": int((observed_valid & ~known).sum()),
                               "available": int(observed_valid.sum())})
            valid &= ~np.ma.getmaskarray(qc) & (qc.filled(1) == 0)
        n = int(valid.sum())
        extra = {"analysis_group": groups[-1], "qc_groups": qcs}
        if monitoring:
            coordinates = {}
            metadata = ds.groups.get("MetaData")
            if metadata is not None:
                for name in ("latitude", "longitude", "pressure", "height", "impactHeightRO"):
                    var = metadata.variables.get(name)
                    if var is not None and var.dimensions == dimensions[0]:
                        coordinates[name] = (np.ma.asarray(var[:], dtype=float).filled(np.nan)[valid],
                                             getattr(var, "units", ""))
            extra.update({"qc_counts": counts, "coordinates": coordinates,
                     "omb": (arrays[0].data - arrays[1].data)[valid],
                     "oma": (arrays[0].data - arrays[2].data)[valid]})
            if n == 0:
                return {"n": 0, **extra}
        if n == 0:
            raise ValueError('No paired finite observations accepted by QC')
        observed, background, analysis = [a.data[valid] for a in arrays]
        omb, oma = observed - background, observed - analysis
        return {'variable': variable, 'units': units[0], 'n': n,
                'selection': 'paired finite unmasked values; intersection of available QC=0',
                'units_source': 'ObsValue' if any(u is None for u in units[1:]) else 'all groups',
                'omb_bias': float(omb.mean()), 'oma_bias': float(oma.mean()),
                'omb_rmse': float(np.sqrt(np.mean(omb**2))),
                'oma_rmse': float(np.sqrt(np.mean(oma**2))), **extra}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('feedback', type=Path)
    parser.add_argument('--variable', default='airTemperature')
    args = parser.parse_args()
    print(json.dumps(paired_feedback(args.feedback, args.variable), indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
