"""Named, ordered corrections applied to a samples x ions table.

Each correction is a plain dict (so it can be stored in a project recipe and sent
from the browser) with at least ``type`` and ``name``. Values are single numbers,
given once for the project (``value``) or per sample from a metadata column
(``value_column``).

Built-in types:
  moisture   C_dry = C_wet / (1 - H2O/100)
  oxygen     C_ref = C * (O2_ambient - O2_ref) / (O2_ambient - O2_meas)
  dilution   C * DR, DR given directly or as (Q_sample + Q_dilution) / Q_sample
  background C - mean of reference samples, optionally clipped at 0
  k_rate     C * k_default / k_compound for ions with a k in the peak list
  lod        values below 3 sigma of reference samples -> NaN or LOD/2
  factor     C * value
  offset     C + value
  formula    any arithmetic expression of C and metadata columns
"""

from __future__ import annotations

import ast
import operator
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

O2_PRESETS = {"13 %": 13.0, "10 %": 10.0}
DEFAULT_ORDER = ["moisture", "oxygen", "dilution"]


class CorrectionError(ValueError):
    pass


@dataclass
class CorrectionResult:
    samples: pd.DataFrame
    log: list[dict] = field(default_factory=list)

    @property
    def chain_label(self) -> str:
        return ", ".join(e["short"] for e in self.log if e["applied"])


def _per_sample(spec: dict, meta: pd.DataFrame, key: str = "value", col_key: str = "value_column") -> pd.Series:
    """A single value for the project, or one value per sample from a metadata column."""
    if spec.get(col_key):
        col = spec[col_key]
        if col not in meta.columns:
            raise CorrectionError(f"{spec['name']}: metadata column '{col}' not found")
        vals = pd.to_numeric(meta[col], errors="coerce")
        if vals.isna().any():
            missing = list(vals[vals.isna()].index[:3])
            raise CorrectionError(f"{spec['name']}: no numeric '{col}' for samples {missing}")
        return vals
    if spec.get(key) is None:
        raise CorrectionError(f"{spec['name']}: '{key}' is required")
    return pd.Series(float(spec[key]), index=meta.index)


def _scope(spec: dict, samples: pd.DataFrame, annotations: pd.DataFrame | None) -> list[str]:
    scope = spec.get("scope", "all")
    if scope in (None, "all"):
        return list(samples.columns)
    if isinstance(scope, dict) and "columns" in scope:
        cols = [c for c in scope["columns"] if c in samples.columns]
    elif isinstance(scope, dict) and "groups" in scope:
        if annotations is None or "group" not in annotations.columns:
            raise CorrectionError(f"{spec['name']}: group scope needs a peak list with a 'group' column")
        groups = set(scope["groups"])
        cols = [c for c in samples.columns if c in annotations.index and annotations.at[c, "group"] in groups]
    else:
        raise CorrectionError(f"{spec['name']}: scope must be 'all', {{'columns': [...]}} or {{'groups': [...]}}")
    if not cols:
        raise CorrectionError(f"{spec['name']}: scope selects no ions")
    return cols


# ------------------------------------------------------------ safe formulas

_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {"log": np.log, "log10": np.log10, "exp": np.exp, "sqrt": np.sqrt, "abs": np.abs, "min": np.minimum, "max": np.maximum}


def evaluate_formula(expr: str, variables: dict):
    """Evaluate +, -, *, /, **, numbers, named variables and a few math functions. No attribute access or calls beyond _FUNCS."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise CorrectionError(f"Formula syntax error: {e.msg}") from e

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in variables:
                raise CorrectionError(f"Unknown name '{node.id}' in formula; available: {sorted(variables)}")
            return variables[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return _BINOPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](ev(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            return _FUNCS[node.func.id](*[ev(a) for a in node.args])
        raise CorrectionError(f"Formula element not allowed: {ast.dump(node)[:40]}")

    return ev(tree)


# ------------------------------------------------------------ correction types


def _moisture(spec, s, meta, ann, cols):
    h2o = _per_sample(spec, meta)
    if ((h2o < 0) | (h2o >= 100)).any():
        raise CorrectionError(f"{spec['name']}: H2O must be between 0 and 100 vol %")
    s[cols] = s[cols].div(1 - h2o / 100, axis=0)
    return f"H2O {_fmt(h2o)} %"


def _oxygen(spec, s, meta, ann, cols):
    ref = spec.get("reference", 13.0)
    ref = O2_PRESETS.get(ref, ref) if isinstance(ref, str) else ref
    ambient = float(spec.get("ambient", 20.9))
    o2 = _per_sample(spec, meta)
    if (o2 >= ambient).any():
        raise CorrectionError(f"{spec['name']}: measured O2 must be below the ambient {ambient} %")
    s[cols] = s[cols].mul((ambient - float(ref)) / (ambient - o2), axis=0)
    return f"O2 ref {float(ref):g} %"


def _dilution(spec, s, meta, ann, cols):
    if spec.get("q_sample") is not None or spec.get("q_dilution") is not None:
        qs, qd = float(spec["q_sample"]), float(spec["q_dilution"])
        if qs <= 0:
            raise CorrectionError(f"{spec['name']}: sample flow must be positive")
        dr = pd.Series((qs + qd) / qs, index=meta.index)
    else:
        dr = _per_sample(spec, meta)
    if (dr <= 0).any():
        raise CorrectionError(f"{spec['name']}: dilution ratio must be positive")
    s[cols] = s[cols].mul(dr, axis=0)
    return f"DR {_fmt(dr)}"


def _reference_rows(spec, meta) -> pd.Index:
    ref = spec.get("reference_samples")
    if isinstance(ref, dict):  # {"column": "phase", "equals": "B1"}
        rows = meta.index[meta[ref["column"]].astype(str) == str(ref["equals"])]
    else:
        rows = pd.Index(ref or [])
    if len(rows) == 0:
        raise CorrectionError(f"{spec['name']}: choose at least one reference (blank) sample")
    return rows


def _background(spec, s, meta, ann, cols):
    rows = _reference_rows(spec, meta)
    bg = s.loc[rows, cols].mean()
    s[cols] = s[cols] - bg
    if spec.get("clip_zero", True):
        s[cols] = s[cols].clip(lower=0)
    return f"blank n={len(rows)}"


def _lod(spec, s, meta, ann, cols):
    rows = _reference_rows(spec, meta)
    lod = 3 * s.loc[rows, cols].std()
    below = s[cols] < lod
    s[cols] = s[cols].mask(below, lod / 2 if spec.get("replace", "half") == "half" else np.nan, axis=1)
    return "LOD 3σ"


def _k_rate(spec, s, meta, ann, cols):
    if ann is None:
        raise CorrectionError(f"{spec['name']}: needs a peak list with k-rates")
    field_ = spec.get("field", "k_120Td")
    if field_ not in ann.columns:
        raise CorrectionError(f"{spec['name']}: peak list has no '{field_}' column")
    k_default = float(spec.get("k_default", 2.0))
    k = pd.to_numeric(ann[field_], errors="coerce").reindex(cols)
    have = k.dropna().index
    s[have] = s[have].mul(k_default / k[have], axis=1)
    return f"k {field_.removeprefix('k_')}"


def _factor(spec, s, meta, ann, cols):
    s[cols] = s[cols].mul(_per_sample(spec, meta), axis=0)
    return f"×{_fmt(_per_sample(spec, meta))}"


def _offset(spec, s, meta, ann, cols):
    s[cols] = s[cols].add(_per_sample(spec, meta), axis=0)
    return f"+{_fmt(_per_sample(spec, meta))}"


def _formula(spec, s, meta, ann, cols):
    expr = spec.get("expression")
    if not expr:
        raise CorrectionError(f"{spec['name']}: 'expression' is required, e.g. 'C * 1.05'")
    variables = {
        str(c): pd.to_numeric(meta[c], errors="coerce").to_numpy()[:, None]
        for c in meta.columns
        if str(c).isidentifier() and pd.api.types.is_numeric_dtype(pd.to_numeric(meta[c], errors="coerce"))
    }
    variables["C"] = s[cols].to_numpy(dtype=float)
    result = evaluate_formula(expr, variables)
    s[cols] = np.broadcast_to(result, s[cols].shape)
    return spec.get("short") or expr


HANDLERS = {
    "moisture": _moisture,
    "oxygen": _oxygen,
    "dilution": _dilution,
    "background": _background,
    "lod": _lod,
    "k_rate": _k_rate,
    "factor": _factor,
    "offset": _offset,
    "formula": _formula,
}


def _fmt(values: pd.Series) -> str:
    u = values.unique()
    return f"{u[0]:g}" if len(u) == 1 else "per sample"


def apply_corrections(
    samples: pd.DataFrame,
    meta: pd.DataFrame,
    chain: list[dict],
    annotations: pd.DataFrame | None = None,
) -> CorrectionResult:
    """Apply corrections in order. Disabled entries (``enabled: false``) are logged but skipped."""
    s = samples.astype(float).copy()
    meta = meta.reindex(s.index)
    log = []
    for i, spec in enumerate(chain):
        spec = {"name": spec.get("type", f"correction {i + 1}"), **spec}
        kind = spec.get("type")
        if kind not in HANDLERS:
            raise CorrectionError(f"Unknown correction type '{kind}'")
        if not spec.get("enabled", True):
            log.append({"name": spec["name"], "type": kind, "applied": False, "short": "", "ions": 0})
            continue
        cols = _scope(spec, s, annotations)
        short = HANDLERS[kind](spec, s, meta, annotations, cols)
        log.append(
            {
                "name": spec["name"],
                "type": kind,
                "applied": True,
                "short": spec.get("short") or short,
                "ions": len(cols),
                "description": spec.get("description", ""),
                "units_before": spec.get("units_before"),
                "units_after": spec.get("units_after"),
            }
        )
        if spec.get("units_before") and i > 0:
            prev = next((e["units_after"] for e in reversed(log[:-1]) if e.get("units_after")), None)
            if prev and prev != spec["units_before"]:
                log[-1]["warning"] = f"expects {spec['units_before']} but previous step gives {prev}"
    return CorrectionResult(samples=s, log=log)
