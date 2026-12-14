import io
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ptrms import corrections as co
from ptrms import importers as im
from ptrms import processing as pr
from ptrms import stats as stt


def _load(export_bytes, peaklist_bytes, logsheet_bytes):
    m = im.read_measurement(export_bytes, "ionicon")
    pl = im.read_peaklist(peaklist_bytes)
    lg = im.read_logsheet(logsheet_bytes)
    return m, pl, lg


def test_ionicon_export_parses_time_and_headers(export_bytes):
    m = im.read_measurement(export_bytes, "ionicon")
    assert m.data.shape == (3600, 3)
    assert m.data.index[0] == pd.Timestamp("2024-12-04 09:00:00")
    assert list(m.ions["mz"]) == [33.033, 59.049, 79.054]
    assert m.ions["quantity"].unique().tolist() == ["Conc"]
    assert [str(d) for d in m.days] == ["2024-12-04", "2024-12-11"]


def test_peaklist_trims_headers_and_finds_k_rates(peaklist_bytes):
    pl = im.read_peaklist(peaklist_bytes)
    assert {"mz", "formula", "compound", "group", "k_120Td"} <= set(pl.columns)
    assert im.k_rate_fields(pl) == ["k_120Td"]


def test_logsheet_becomes_phase_rows(logsheet_bytes):
    lg = im.read_logsheet(logsheet_bytes)
    assert len(lg) == 4
    assert lg["condition"].tolist() == ["Reference", "Reference", "Catalyst", "Catalyst"]
    assert lg.loc[2, "note"] == "Outlier"
    assert lg.loc[0, "end"] == pd.Timestamp("2024-12-04 09:29:00")


def test_matching_respects_tolerance(export_bytes, peaklist_bytes):
    m = im.read_measurement(export_bytes)
    pl = im.read_peaklist(peaklist_bytes)
    tight = pr.match_ions(m.ions, pl, 0.002)
    loose = pr.match_ions(m.ions, pl, 0.005)
    assert tight["matched"].tolist() == [True, True, False]
    assert loose["matched"].tolist() == [True, True, True]
    assert pr.ion_label(loose.iloc[1]) == "m59.049 Acetone"


def test_resample_does_not_invent_gaps(export_bytes):
    m = im.read_measurement(export_bytes)
    r = pr.resample(m, "10s")
    assert len(r) == 2 * 360
    ri = pr.resample(m, "5s", "interpolate")
    # nothing between the two measurement days
    assert not ((ri.index > "2024-12-04 10:01") & (ri.index < "2024-12-11 08:59")).any()


def test_phase_average_and_trim(export_bytes, logsheet_bytes):
    m = im.read_measurement(export_bytes)
    lg = im.read_logsheet(logsheet_bytes)
    s, meta = pr.phase_average(m.data, lg, trim_start_s=60)
    assert len(s) == 4
    assert meta["n_points"].iloc[0] == 28 * 30 + 1
    b1, b2 = s.iloc[0, 0], s.iloc[1, 0]
    assert b1 == pytest.approx(10, abs=0.2) and b2 == pytest.approx(15, abs=0.2)


def _samples():
    s = pd.DataFrame({"a": [10.0, 20.0], "b": [1.0, 2.0]}, index=["s1", "s2"])
    meta = pd.DataFrame({"phase": ["B1", "B2"], "h2o": [10.0, 20.0], "o2": [15.0, 15.0]}, index=["s1", "s2"])
    return s, meta


def test_moisture_oxygen_dilution_formulas():
    s, meta = _samples()
    r = co.apply_corrections(
        s,
        meta,
        [
            {"type": "moisture", "value_column": "h2o"},
            {"type": "oxygen", "value_column": "o2", "reference": "13 %"},
            {"type": "dilution", "q_sample": 1, "q_dilution": 4},
        ],
    )
    o2f = (20.9 - 13) / (20.9 - 15)
    assert r.samples.at["s1", "a"] == pytest.approx(10 / 0.9 * o2f * 5)
    assert r.samples.at["s2", "b"] == pytest.approx(2 / 0.8 * o2f * 5)
    assert r.chain_label == "H2O per sample %, O2 ref 13 %, DR 5"


def test_oxygen_10_percent_preset_and_single_value():
    s, meta = _samples()
    r = co.apply_corrections(s, meta, [{"type": "oxygen", "value": 6, "reference": "10 %"}])
    assert r.samples.at["s1", "a"] == pytest.approx(10 * (20.9 - 10) / (20.9 - 6))


def test_custom_corrections_named_scoped_and_toggleable():
    s, meta = _samples()
    chain = [
        {"type": "formula", "name": "Line loss 5 %", "expression": "C * 1.05", "scope": {"columns": ["a"]}, "short": "line loss"},
        {"type": "factor", "name": "Unused", "value": 100, "enabled": False},
        {"type": "background", "name": "Blank", "reference_samples": {"column": "phase", "equals": "B1"}},
    ]
    r = co.apply_corrections(s, meta, chain)
    assert r.samples.at["s2", "a"] == pytest.approx(21 - 10.5)
    assert r.samples.at["s1", "b"] == 0
    assert [e["applied"] for e in r.log] == [True, False, True]
    assert r.log[0]["name"] == "Line loss 5 %"


def test_formula_rejects_unsafe_code():
    s, meta = _samples()
    with pytest.raises(co.CorrectionError):
        co.apply_corrections(s, meta, [{"type": "formula", "expression": "__import__('os').system('ls')"}])


def test_k_rate_rescaling():
    s, meta = _samples()
    ann = pd.DataFrame({"k_120Td": [2.5, np.nan]}, index=["a", "b"])
    r = co.apply_corrections(s, meta, [{"type": "k_rate", "field": "k_120Td", "k_default": 2.0}], ann)
    assert r.samples.at["s1", "a"] == pytest.approx(10 * 2 / 2.5)
    assert r.samples.at["s1", "b"] == 1.0


def test_stats_on_synthetic_groups():
    rng = np.random.default_rng(1)
    x = pd.DataFrame(rng.normal(0, 1, (12, 4)), columns=list("abcd"), index=[f"s{i}" for i in range(12)])
    x.loc["s6":, "a"] += 5
    g = pd.Series(["A"] * 6 + ["B"] * 6, index=x.index)
    meta = pd.DataFrame({"condition": g, "phase": ["P1", "P2"] * 6})
    t = stt.ttest(x, g, "A", "B")
    assert t.index[0] == "a" and t.loc["a", "p_fdr"] < 0.01
    a1 = stt.anova_oneway(x, g)
    assert a1["table"].index[0] == "a" and len(a1["posthoc"]) == 4
    a2 = stt.anova_twoway(x, meta, "condition", "phase")
    assert a2.loc["a", "p condition"] < 0.01
    p = stt.pca(stt.prepare(x, scaling="auto"))
    assert p["explained"].sum() <= 1 and p["scores"].shape == (12, 3)


@pytest.mark.skipif(not os.environ.get("PTRMS_EXAMPLE_DIR"), reason="set PTRMS_EXAMPLE_DIR to run on real example files")
def test_real_example_files():
    d = Path(os.environ["PTRMS_EXAMPLE_DIR"])
    m = im.read_measurement(d / "AGCC_exported.txt")
    lg = im.read_logsheet(next(d.glob("*logsheet*.xlsx")))
    s, meta = pr.phase_average(pr.resample(m, "2s"), lg)
    assert len(s) > 0 and s.shape[1] == m.data.shape[1]
