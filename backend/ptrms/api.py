"""FastAPI app: guest sessions holding one study (export + peak list + log sheet)."""

from __future__ import annotations

import io
import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import corrections as corr
from . import importers as im
from . import processing as proc
from . import stats as stt

MAX_UPLOAD_MB = 200
SESSION_TTL_S = 24 * 3600  # guest data is deleted after 24 h without use


@dataclass
class Study:
    created: float = field(default_factory=time.time)
    touched: float = field(default_factory=time.time)
    measurement: im.Measurement | None = None
    peaklist: pd.DataFrame | None = None
    logsheet: pd.DataFrame | None = None
    matches: pd.DataFrame | None = None
    resampled: pd.DataFrame | None = None
    samples: pd.DataFrame | None = None
    meta: pd.DataFrame | None = None
    corrected: pd.DataFrame | None = None
    correction_log: list = field(default_factory=list)
    settings: dict = field(default_factory=dict)

    def annotations(self) -> pd.DataFrame | None:
        return None if self.matches is None else self.matches.set_index("column")

    def table(self) -> pd.DataFrame:
        if self.corrected is not None:
            return self.corrected
        if self.samples is not None:
            return self.samples
        raise HTTPException(409, "Run processing first (resampling and phase averaging)")


_studies: dict[str, Study] = {}
_lock = threading.Lock()


def _purge():
    now = time.time()
    with _lock:
        for sid in [k for k, s in _studies.items() if now - s.touched > SESSION_TTL_S]:
            del _studies[sid]


def _get(sid: str) -> Study:
    _purge()
    s = _studies.get(sid)
    if s is None:
        raise HTTPException(404, "Session not found or expired")
    s.touched = time.time()
    return s


def _clean(v):
    """JSON-safe values (NaN/inf -> None, numpy -> python, timestamps -> ISO)."""
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, (np.floating, float)):
        return None if not math.isfinite(float(v)) else float(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, (pd.Timestamp,)):
        return v.isoformat()
    if v is pd.NA or v is pd.NaT:
        return None
    return v


def _records(df: pd.DataFrame, index: str | None = None) -> list[dict]:
    d = df.reset_index() if index else df
    if index and d.columns[0] != index:
        d = d.rename(columns={d.columns[0]: index})
    return _clean(d.astype(object).where(d.notna(), None).to_dict(orient="records"))


async def _read_upload(f: UploadFile) -> bytes:
    data = await f.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File larger than {MAX_UPLOAD_MB} MB")
    return data


def _labels(s: Study, cols) -> dict[str, str]:
    ann = s.annotations()
    out = {}
    for c in cols:
        if ann is not None and c in ann.index:
            out[c] = proc.ion_label(ann.loc[c])
        else:
            h = im.parse_ion_header(c)
            out[c] = f"m{h['mz']:.3f}" if h else c
    return out


app = FastAPI(title="PTR-MS Analyst", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/instruments")
def instruments():
    return [
        {"id": k, "label": v["label"], "available": v["reader"] is not None, "supports": v["supports"]}
        for k, v in im.INSTRUMENTS.items()
    ]


@app.get("/api/corrections/types")
def correction_types():
    return {
        "types": list(corr.HANDLERS),
        "o2_presets": corr.O2_PRESETS,
        "default_order": corr.DEFAULT_ORDER,
    }


@app.post("/api/sessions")
def create_session():
    _purge()
    sid = uuid.uuid4().hex
    with _lock:
        _studies[sid] = Study()
    return {"session": sid, "expires_after_hours": SESSION_TTL_S / 3600}


@app.delete("/api/sessions/{sid}")
def delete_session(sid: str):
    with _lock:
        _studies.pop(sid, None)
    return {"deleted": True}


@app.post("/api/sessions/{sid}/measurement")
async def upload_measurement(sid: str, file: UploadFile = File(...), instrument: str = Form("ionicon")):
    s = _get(sid)
    raw = await _read_upload(file)
    try:
        buf = io.BytesIO(raw)
        buf.name = file.filename or ""
        s.measurement = im.read_measurement(buf, instrument)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    s.resampled = s.samples = s.corrected = None
    if s.peaklist is not None:
        s.matches = proc.match_ions(s.measurement.ions, s.peaklist)
    m = s.measurement
    return {
        "instrument": instrument,
        "supports": im.INSTRUMENTS[instrument]["supports"],
        "rows": len(m.data),
        "ions": len(m.ions),
        "start": m.data.index.min().isoformat(),
        "end": m.data.index.max().isoformat(),
        "days": [str(d) for d in m.days],
        "median_interval_s": float(m.data.index.to_series().diff().dt.total_seconds().median()),
    }


@app.post("/api/sessions/{sid}/peaklist")
async def upload_peaklist(sid: str, file: UploadFile = File(...)):
    s = _get(sid)
    try:
        buf = io.BytesIO(await _read_upload(file))
        buf.name = file.filename or ""
        s.peaklist = im.read_peaklist(buf)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if s.measurement is not None:
        s.matches = proc.match_ions(s.measurement.ions, s.peaklist)
    return {
        "ions": len(s.peaklist),
        "columns": list(s.peaklist.columns),
        "k_rate_fields": im.k_rate_fields(s.peaklist),
        "groups": sorted(s.peaklist["group"].dropna().unique().tolist()) if "group" in s.peaklist else [],
    }


@app.post("/api/sessions/{sid}/logsheet")
async def upload_logsheet(sid: str, file: UploadFile = File(...)):
    s = _get(sid)
    try:
        buf = io.BytesIO(await _read_upload(file))
        buf.name = file.filename or ""
        s.logsheet = im.read_logsheet(buf)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    lg = s.logsheet
    days_in_data = set(str(d) for d in s.measurement.days) if s.measurement else set()
    return {
        "phases": len(lg),
        "days": sorted({str(d) for d in lg["date"]}),
        "days_with_data": sorted({str(d) for d in lg["date"]} & days_in_data),
        "conditions": sorted(lg["condition"].unique().tolist()),
        "phase_names": list(dict.fromkeys(lg["phase"])),
        "notes": _records(lg.loc[lg["note"] != "", ["date", "condition", "note"]].drop_duplicates().astype(str)),
    }


class MatchRequest(BaseModel):
    tolerance: float = 0.005
    unit: str = "Da"
    overrides: dict[str, bool] = Field(default_factory=dict, description="column -> accept (true) / reject (false)")


@app.post("/api/sessions/{sid}/match")
def match(sid: str, req: MatchRequest):
    s = _get(sid)
    if s.measurement is None or s.peaklist is None:
        raise HTTPException(409, "Upload a measurement and a peak list first")
    mt = proc.match_ions(s.measurement.ions, s.peaklist, req.tolerance, req.unit)
    for col, accept in req.overrides.items():
        mask = mt["column"] == col
        if not accept:
            for c in mt.columns:
                if c not in ("column", "mz", "ref_mz", "delta", "delta_ppm"):
                    mt.loc[mask, c] = None
            mt.loc[mask, "matched"] = False
    s.matches = mt
    return {"matched": int(mt["matched"].sum()), "total": len(mt), "table": _records(mt)}


@app.get("/api/sessions/{sid}/ions")
def ions(sid: str):
    s = _get(sid)
    if s.measurement is None:
        raise HTTPException(409, "Upload a measurement first")
    cols = list(s.measurement.data.columns)
    labels = _labels(s, cols)
    ann = s.annotations()
    return [
        {
            "column": c,
            "label": labels[c],
            "mz": float(s.measurement.ions.loc[s.measurement.ions["column"] == c, "mz"].iloc[0]),
            "group": (ann.at[c, "group"] if ann is not None and "group" in ann.columns and pd.notna(ann.at[c, "group"]) else None),
            "median": _clean(s.measurement.data[c].median()),
        }
        for c in cols
    ]


class ProcessRequest(BaseModel):
    interval: str = "2s"
    method: str = "mean"
    phase_stat: str = "mean"
    trim_start_s: float = 0
    trim_end_s: float = 0
    exclude_notes: list[str] = Field(default_factory=list, description="Drop days whose log note contains any of these words")


@app.post("/api/sessions/{sid}/process")
def process(sid: str, req: ProcessRequest):
    s = _get(sid)
    if s.measurement is None:
        raise HTTPException(409, "Upload a measurement first")
    try:
        s.resampled = proc.resample(s.measurement, req.interval, req.method)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    s.settings["process"] = req.model_dump()
    s.corrected, s.correction_log = None, []
    if s.logsheet is None:
        s.samples = s.meta = None
        return {"resampled_rows": len(s.resampled), "samples": 0, "message": "Upload a log sheet to average phases into samples"}
    lg = s.logsheet
    for word in req.exclude_notes:
        lg = lg[~lg["note"].str.contains(word, case=False, na=False)]
    s.samples, s.meta = proc.phase_average(s.resampled, lg, req.phase_stat, req.trim_start_s, req.trim_end_s)
    return {
        "resampled_rows": len(s.resampled),
        "samples": len(s.samples),
        "metadata": _records(s.meta.drop(columns=["sample_id"]), index="sample_id") if len(s.samples) else [],
    }


class MetaUpdate(BaseModel):
    values: dict[str, dict[str, float | str | None]] = Field(description="column -> {sample_id: value}")


@app.post("/api/sessions/{sid}/metadata")
def update_metadata(sid: str, req: MetaUpdate):
    """Add per-sample single values (H2O, O2, DR, ...) as metadata columns."""
    s = _get(sid)
    if s.meta is None:
        raise HTTPException(409, "Run processing first")
    for col, vals in req.values.items():
        s.meta[col] = pd.Series(vals).reindex(s.meta.index)
    return {"columns": list(s.meta.columns)}


class CorrectionsRequest(BaseModel):
    chain: list[dict]


@app.post("/api/sessions/{sid}/corrections")
def corrections(sid: str, req: CorrectionsRequest):
    s = _get(sid)
    if s.samples is None:
        raise HTTPException(409, "Run processing first")
    try:
        res = corr.apply_corrections(s.samples, s.meta, req.chain, s.annotations())
    except corr.CorrectionError as e:
        raise HTTPException(422, str(e)) from e
    s.corrected, s.correction_log = res.samples, res.log
    s.settings["corrections"] = req.chain
    return {"log": _clean(res.log), "chain_label": res.chain_label}


@app.get("/api/sessions/{sid}/timeseries")
def timeseries(sid: str, ions: str, day: str | None = None, max_points: int = 20000, gap_s: float = 60):
    s = _get(sid)
    if s.measurement is None:
        raise HTTPException(409, "Upload a measurement first")
    data = s.resampled if s.resampled is not None else s.measurement.data
    if day:
        data = data.loc[data.index.normalize() == pd.Timestamp(day)]
        if data.empty:
            raise HTTPException(422, f"No data on {day}")
    cols = [c for c in ions.split("|") if c in data.columns]
    if not cols:
        raise HTTPException(422, "No known ion columns requested")
    d = data[cols]
    if len(d) > max_points:
        d = d.iloc[:: math.ceil(len(d) / max_points)]
    # insert an empty row inside each measurement pause so plotted lines break there
    gaps = d.index.to_series().diff() > pd.Timedelta(seconds=gap_s)
    if gaps.any():
        breaks = pd.DataFrame(np.nan, index=d.index[gaps.to_numpy()] - pd.Timedelta(seconds=1), columns=d.columns)
        d = pd.concat([d, breaks]).sort_index()
    labels = _labels(s, cols)
    phases = []
    if s.logsheet is not None:
        days = {str(x) for x in data.index.normalize().date}
        lg = s.logsheet[s.logsheet["date"].astype(str).isin(days)]
        phases = _records(lg.astype({"date": str}))
    return {
        "time": [t.isoformat() for t in d.index],
        "series": [{"column": c, "label": labels[c], "values": _clean(d[c].tolist())} for c in cols],
        "phases": phases,
    }


def _table_with_labels(s: Study) -> pd.DataFrame:
    t = s.table()
    return t.rename(columns=_labels(s, t.columns))


@app.get("/api/sessions/{sid}/samples")
def samples(sid: str):
    s = _get(sid)
    t = s.table()
    return {
        "columns": [{"column": c, "label": l} for c, l in _labels(s, t.columns).items()],
        "metadata": _records(s.meta.drop(columns=["sample_id"]), index="sample_id"),
        "values": _clean(t.to_numpy().tolist()),
        "index": list(t.index),
        "corrections": s.correction_log,
    }


@app.get("/api/sessions/{sid}/export/samples.csv")
def export_samples(sid: str):
    s = _get(sid)
    t = _table_with_labels(s)
    chain = ", ".join(e["short"] for e in s.correction_log if e.get("applied"))
    if chain:
        t.columns = [f"{c} ({chain})" for c in t.columns]
    out = s.meta.drop(columns=["sample_id"]).join(t)
    buf = io.StringIO()
    out.to_csv(buf)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=samples.csv"})


@app.get("/api/sessions/{sid}/export/report.json")
def export_report(sid: str):
    s = _get(sid)
    return _clean({
        "instrument": s.measurement.instrument if s.measurement else None,
        "settings": s.settings,
        "corrections": s.correction_log,
        "samples": len(s.samples) if s.samples is not None else 0,
        "matched_ions": int(s.matches["matched"].sum()) if s.matches is not None else None,
    })


class PrepOptions(BaseModel):
    ions: list[str] | None = None
    max_missing: float = 0.5
    impute: str = "half_min"
    transform: str = "log10"
    scaling: str = "auto"


class StatsRequest(BaseModel):
    test: str  # ttest | anova1 | anova2 | pca | correlation | heatmap
    prep: PrepOptions = Field(default_factory=PrepOptions)
    factor: str = "condition"
    factor_b: str = "phase"
    group_a: str | None = None
    group_b: str | None = None
    paired: bool = False
    nonparametric: bool = False
    interaction: bool = True
    n_components: int = 3
    method: str = "pearson"


@app.post("/api/sessions/{sid}/stats")
def run_stats(sid: str, req: StatsRequest):
    s = _get(sid)
    raw = s.table()
    if req.prep.ions:
        raw = raw[[c for c in req.prep.ions if c in raw.columns]]
    try:
        x = stt.prepare(raw, req.prep.max_missing, req.prep.impute, req.prep.transform, req.prep.scaling)
        labels = _labels(s, x.columns)
        meta = s.meta.reindex(x.index)
        if req.test == "ttest":
            r = stt.ttest(x, meta[req.factor].astype(str), req.group_a, req.group_b, req.paired, nonparametric=req.nonparametric, raw=raw)
            return {"table": _records(r.rename(index=labels), index="ion")}
        if req.test == "anova1":
            r = stt.anova_oneway(x, meta[req.factor].astype(str), req.nonparametric)
            post = r["posthoc"]
            if len(post):
                post["ion"] = post["ion"].map(labels)
            return {"table": _records(r["table"].rename(index=labels), index="ion"), "posthoc": _records(post)}
        if req.test == "anova2":
            r = stt.anova_twoway(x, meta, req.factor, req.factor_b, req.interaction)
            return {"table": _records(r.rename(index=labels), index="ion")}
        if req.test == "pca":
            r = stt.pca(x, req.n_components)
            return {
                "scores": _records(r["scores"], index="sample_id"),
                "loadings": _records(r["loadings"].rename(index=labels), index="ion"),
                "explained": _clean(r["explained"].to_dict()),
                "metadata": _records(meta.drop(columns=["sample_id"]).astype(str), index="sample_id"),
            }
        if req.test == "correlation":
            c = stt.correlation(x, req.method).rename(index=labels, columns=labels)
            return {"labels": list(c.columns), "matrix": _clean(c.to_numpy().tolist())}
        if req.test == "heatmap":
            o = stt.cluster_order(x)
            h = x.loc[o["rows"], o["columns"]]
            return {"rows": list(h.index), "columns": [labels[c] for c in h.columns], "matrix": _clean(h.to_numpy().tolist())}
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e)) from e
    raise HTTPException(422, f"Unknown test '{req.test}'")


# Serve the built frontend when present (single-container deploy).
_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _dist.is_dir():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        target = _dist / path
        return FileResponse(target if target.is_file() else _dist / "index.html")
