"""m/z matching, time resampling and phase averaging."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .importers import Measurement


def match_ions(ions: pd.DataFrame, peaklist: pd.DataFrame, tolerance: float = 0.005, unit: str = "Da") -> pd.DataFrame:
    """Match each measured ion to the nearest peak list entry within a tolerance.

    unit: "Da" (absolute m/z difference) or "ppm".
    Returns one row per measured ion with the matched peak list fields, ``delta`` and ``matched``.
    """
    ref = peaklist.sort_values("mz").reset_index(drop=True)
    ref_mz = ref["mz"].to_numpy()
    out = []
    for _, ion in ions.iterrows():
        idx = int(np.argmin(np.abs(ref_mz - ion["mz"]))) if len(ref_mz) else -1
        row = {"column": ion["column"], "mz": ion["mz"]}
        if idx >= 0:
            delta = float(ion["mz"] - ref_mz[idx])
            limit = tolerance if unit == "Da" else ion["mz"] * tolerance * 1e-6
            row.update(
                {
                    "ref_mz": float(ref_mz[idx]),
                    "delta": delta,
                    "delta_ppm": delta / ion["mz"] * 1e6,
                    "matched": abs(delta) <= limit,
                }
            )
            for c in ref.columns:
                if c != "mz":
                    row[c] = ref.at[idx, c] if row["matched"] else None
        else:
            row.update({"ref_mz": None, "delta": None, "delta_ppm": None, "matched": False})
        out.append(row)
    return pd.DataFrame(out)


def ion_label(match_row: pd.Series | dict) -> str:
    """Readable column name: 'm59.059 Acetone' when annotated, else 'm59.059'."""
    name = f"m{match_row['mz']:.3f}"
    compound = match_row.get("compound") if hasattr(match_row, "get") else None
    if compound is not None and isinstance(compound, str) and compound and compound.lower() != "nan":
        name += f" {compound}"
    return name


def resample(m: Measurement, interval: str = "2s", method: str = "mean", max_gap: str | None = "60s") -> pd.DataFrame:
    """Put irregular timestamps on a fixed grid.

    method: "mean" or "median" aggregate rows inside each bin; "interpolate" fills
    the grid by time interpolation, but never across gaps longer than ``max_gap``.
    Bins with no data stay empty (NaN) so measurement pauses are not invented.
    """
    data = m.data
    if method in ("mean", "median"):
        out = getattr(data.resample(interval, origin="start_day"), method)()
        return out.dropna(how="all")
    if method == "interpolate":
        grid = pd.date_range(data.index.min().floor(interval), data.index.max().ceil(interval), freq=interval)
        merged = data.reindex(data.index.union(grid))
        filled = merged.interpolate(method="time", limit_area="inside")
        if max_gap:
            # blank grid points that fall inside a gap between measurements
            prev_t = pd.Series(data.index, index=data.index).reindex(merged.index, method="ffill")
            next_t = pd.Series(data.index, index=data.index).reindex(merged.index, method="bfill")
            gap = (next_t - prev_t) > pd.Timedelta(max_gap)
            filled[gap.to_numpy()] = np.nan
        return filled.reindex(grid).dropna(how="all")
    raise ValueError("method must be 'mean', 'median' or 'interpolate'")


def phase_average(
    data: pd.DataFrame,
    phases: pd.DataFrame,
    stat: str = "mean",
    trim_start_s: float = 0,
    trim_end_s: float = 0,
    min_points: int = 1,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Average each log sheet phase window into one sample.

    Returns (samples, metadata): samples is samples x ions, metadata has
    sample_id, date, condition, phase, start, end, n_points, note.
    """
    rows, meta = [], []
    for _, p in phases.iterrows():
        t0 = p["start"] + pd.Timedelta(seconds=trim_start_s)
        t1 = p["end"] - pd.Timedelta(seconds=trim_end_s)
        window = data.loc[(data.index >= t0) & (data.index <= t1)]
        if len(window) < min_points:
            continue
        sid = f"{p['date']}_{p['condition']}_{p['phase']}".replace(" ", "-")
        rows.append(getattr(window, stat)().rename(sid))
        meta.append(
            {
                "sample_id": sid,
                "date": str(p["date"]),
                "condition": p["condition"],
                "phase": p["phase"],
                "start": p["start"],
                "end": p["end"],
                "n_points": len(window),
                "note": p.get("note", ""),
            }
        )
    if not rows:
        return pd.DataFrame(columns=data.columns), pd.DataFrame(columns=["sample_id"])
    samples = pd.DataFrame(rows)
    samples.index.name = "sample_id"
    return samples, pd.DataFrame(meta).set_index("sample_id", drop=False)
