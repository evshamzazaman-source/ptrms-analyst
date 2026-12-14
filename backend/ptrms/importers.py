"""Readers for PTR-MS measurement exports, peak lists and log sheets.

Every measurement importer returns a :class:`Measurement`: a time-indexed
frame of ion signals plus a table describing each ion column. New vendors are
added by writing one function and registering it in ``INSTRUMENTS``.
"""

from __future__ import annotations

import datetime as dt
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable

import numpy as np
import pandas as pd

Source = str | Path | BinaryIO | bytes

# Excel stores dates as days since 1899-12-30; Ionicon IDA exports AbsTime this way.
EXCEL_EPOCH = pd.Timestamp("1899-12-30")

# "m59.059 (m59_Peak0) (Conc)" -> mz=59.059, peak="m59_Peak0", quantity="Conc"
IONICON_HEADER = re.compile(r"^m(?P<mz>\d+(?:\.\d+)?)\s*(?:\((?P<peak>[^)]*)\))?\s*(?:\((?P<qty>[^)]*)\))?\s*$")


@dataclass
class Measurement:
    """Ion signals over time.

    data: DatetimeIndex named ``time``; one float column per ion.
    ions: one row per ion column with ``column``, ``mz``, ``peak``, ``quantity``.
    files: per-row source file label (or None), aligned with ``data``.
    """

    data: pd.DataFrame
    ions: pd.DataFrame
    instrument: str
    files: pd.Series | None = None

    @property
    def days(self) -> list[dt.date]:
        return sorted(set(self.data.index.date))


def _as_buffer(src: Source) -> io.BytesIO | str | Path:
    if isinstance(src, bytes):
        return io.BytesIO(src)
    return src


def _sniff_sep(first_line: str) -> str:
    counts = {sep: first_line.count(sep) for sep in ("\t", ";", ",")}
    return max(counts, key=counts.get)


def _read_table(src: Source) -> pd.DataFrame:
    """Read CSV/TSV/TXT or Excel into a frame, detecting the separator."""
    name = str(getattr(src, "name", src)) if not isinstance(src, bytes) else ""
    buf = _as_buffer(src)
    if name.lower().endswith((".xlsx", ".xls")) or _looks_like_xlsx(buf):
        return pd.read_excel(buf)
    if isinstance(buf, (str, Path)):
        with open(buf, encoding="utf-8", errors="replace") as fh:
            first = fh.readline()
    else:
        pos = buf.tell()
        first = buf.readline().decode("utf-8", errors="replace")
        buf.seek(pos)
    return pd.read_csv(buf, sep=_sniff_sep(first), low_memory=False)


def _looks_like_xlsx(buf) -> bool:
    if isinstance(buf, (str, Path)):
        try:
            with open(buf, "rb") as fh:
                return fh.read(4) == b"PK\x03\x04"
        except OSError:
            return False
    pos = buf.tell()
    head = buf.read(4)
    buf.seek(pos)
    return head == b"PK\x03\x04"


def _clean_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    return df.loc[:, [c for c in df.columns if not c.startswith("Unnamed:")] or df.columns]


def parse_ion_header(col: str) -> dict | None:
    m = IONICON_HEADER.match(col.strip())
    if not m:
        return None
    return {
        "column": col,
        "mz": float(m["mz"]),
        "peak": m["peak"] or "",
        "quantity": m["qty"] or "",
    }


def _parse_time(series: pd.Series) -> pd.DatetimeIndex:
    """Accept Excel serial days, epoch seconds or date strings."""
    if pd.api.types.is_numeric_dtype(series):
        values = series.astype(float)
        if values.between(20000, 80000).all():  # Excel serial days (1954-2119)
            # float days carry ~1 us of rounding noise; snap to milliseconds so window edges are exact
            return pd.DatetimeIndex(EXCEL_EPOCH + pd.to_timedelta(values, unit="D")).round("ms")
        if values.gt(1e8).all():  # unix seconds
            return pd.DatetimeIndex(pd.to_datetime(values, unit="s"))
        raise ValueError("Numeric time column is neither Excel serial days nor unix seconds")
    return pd.DatetimeIndex(pd.to_datetime(series, errors="raise"))


def read_ionicon_export(src: Source) -> Measurement:
    """Ionicon IDA / PTR-MS Viewer export: AbsTime, RelTime, Cycle, ..., ion columns."""
    df = _clean_columns(_read_table(src))
    if "AbsTime" not in df.columns:
        raise ValueError("Ionicon export needs an 'AbsTime' column")
    ions = [h for c in df.columns if (h := parse_ion_header(c))]
    if not ions:
        raise ValueError("No ion columns like 'm59.049 (...) (Conc)' found")
    time = _parse_time(df["AbsTime"])
    data = df[[i["column"] for i in ions]].apply(pd.to_numeric, errors="coerce")
    data.index = time.rename("time")
    files = df["Filename"].set_axis(data.index) if "Filename" in df.columns else None
    return Measurement(data=data.sort_index(), ions=pd.DataFrame(ions), instrument="ionicon", files=files)


def read_generic_table(src: Source, time_column: str | None = None) -> Measurement:
    """Generic CSV: one time column, then one column per ion named by m/z (e.g. 'm59.049' or '59.049')."""
    df = _clean_columns(_read_table(src))
    time_column = time_column or next(
        (c for c in df.columns if c.lower() in {"time", "datetime", "timestamp", "abstime", "date"}), df.columns[0]
    )
    ions = []
    for c in df.columns:
        if c == time_column:
            continue
        h = parse_ion_header(c) or parse_ion_header("m" + c)
        if h:
            h["column"] = c
            ions.append(h)
    if not ions:
        raise ValueError("No m/z columns found; name them like 'm59.049' or '59.049'")
    data = df[[i["column"] for i in ions]].apply(pd.to_numeric, errors="coerce")
    data.index = _parse_time(df[time_column]).rename("time")
    return Measurement(data=data.sort_index(), ions=pd.DataFrame(ions), instrument="generic")


# Instrument selector. Each entry: label, reader, which features its files support.
INSTRUMENTS: dict[str, dict] = {
    "ionicon": {
        "label": "Ionicon (IDA / PTR-MS Viewer export)",
        "reader": read_ionicon_export,
        "supports": ["concentration", "time_series", "file_segments"],
    },
    "generic": {
        "label": "Generic CSV (time column + m/z columns)",
        "reader": read_generic_table,
        "supports": ["concentration", "time_series"],
    },
    "tofwerk": {
        "label": "Tofwerk / Vocus (TOFWare export) - planned",
        "reader": None,
        "supports": [],
    },
    "ptrwid": {
        "label": "PTRwid export - planned",
        "reader": None,
        "supports": [],
    },
}


def read_measurement(src: Source, instrument: str = "ionicon") -> Measurement:
    entry = INSTRUMENTS.get(instrument)
    if entry is None:
        raise ValueError(f"Unknown instrument '{instrument}'")
    reader: Callable | None = entry["reader"]
    if reader is None:
        raise ValueError(f"Importer for '{entry['label']}' is not available yet; use the generic CSV template")
    return reader(src)


# ---------------------------------------------------------------- peak list

PEAKLIST_ALIASES = {
    "m/z": "mz",
    "mz": "mz",
    "mw": "mw",
    "ion formula": "formula",
    "formula": "formula",
    "possible compound(s)": "compound",
    "compound": "compound",
    "compounds": "compound",
    "group": "group",
}


def read_peaklist(src: Source) -> pd.DataFrame:
    """Peak / compound list: m/z, formula, compound, group, element counts, k-rates per drift field."""
    df = _read_table(src)
    df.columns = [str(c).strip() for c in df.columns]
    rename = {}
    for c in df.columns:
        key = c.lower()
        if key in PEAKLIST_ALIASES:
            rename[c] = PEAKLIST_ALIASES[key]
        elif m := re.match(r"k\s*-?\s*rate[,\s]*(\d+)\s*td", key):
            rename[c] = f"k_{m[1]}Td"
    df = df.rename(columns=rename)
    if "mz" not in df.columns:
        raise ValueError("Peak list needs an 'm/z' column")
    keep = [c for c in df.columns if not c.startswith("Unnamed:")]
    df = df[keep]
    df["mz"] = pd.to_numeric(df["mz"], errors="coerce")
    df = df.dropna(subset=["mz"]).reset_index(drop=True)
    for c in df.columns:
        if c.startswith("k_"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ("formula", "compound", "group"):
        if c in df.columns:
            df[c] = df[c].astype("string").str.strip()
    return df


def k_rate_fields(peaklist: pd.DataFrame) -> list[str]:
    return [c for c in peaklist.columns if c.startswith("k_")]


# ---------------------------------------------------------------- log sheet

PHASE_COL = re.compile(r"^(?P<phase>.+?)[_\s-]+(?P<edge>start|end)$", re.IGNORECASE)


def _to_time(v) -> dt.time | None:
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NaT:
        return None
    if isinstance(v, dt.time):
        return v
    if isinstance(v, (dt.datetime, pd.Timestamp)):
        return v.time()
    if isinstance(v, (int, float)):  # Excel fraction of a day
        secs = round(float(v) * 86400)
        return dt.time(secs // 3600 % 24, secs // 60 % 60, secs % 60)
    return pd.to_datetime(str(v).strip()).time()


def read_logsheet(src: Source) -> pd.DataFrame:
    """Log sheet with Date, Condition, <phase>_start/<phase>_end pairs and optional notes.

    Returns one row per phase: date, condition, phase, start, end, note.
    """
    df = _read_table(src)
    df.columns = [str(c).strip() for c in df.columns]
    lower = {c.lower(): c for c in df.columns}
    if "date" not in lower:
        raise ValueError("Log sheet needs a 'Date' column")
    date_col = lower["date"]
    cond_col = lower.get("condition") or lower.get("group") or lower.get("sample")
    phases: dict[str, dict[str, str]] = {}
    for c in df.columns:
        if m := PHASE_COL.match(c):
            phases.setdefault(m["phase"], {})[m["edge"].lower()] = c
    phases = {p: e for p, e in phases.items() if {"start", "end"} <= e.keys()}
    if not phases:
        raise ValueError("Log sheet needs phase columns like 'B1_start' and 'B1_end'")
    used = {date_col, cond_col, *(c for e in phases.values() for c in e.values())}
    note_cols = [c for c in df.columns if c not in used]

    rows = []
    for _, r in df.iterrows():
        if pd.isna(r[date_col]):
            continue
        day = pd.to_datetime(r[date_col]).date()
        notes = [str(r[c]).strip() for c in note_cols if pd.notna(r[c]) and str(r[c]).strip()]
        for phase, edges in phases.items():
            t0, t1 = _to_time(r[edges["start"]]), _to_time(r[edges["end"]])
            if t0 is None or t1 is None:
                continue
            rows.append(
                {
                    "date": day,
                    "condition": str(r[cond_col]).strip() if cond_col and pd.notna(r[cond_col]) else "",
                    "phase": phase,
                    "start": pd.Timestamp.combine(day, t0),
                    "end": pd.Timestamp.combine(day, t1),
                    "note": "; ".join(notes),
                }
            )
    return pd.DataFrame(rows)
