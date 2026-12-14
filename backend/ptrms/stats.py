"""Data preparation and statistical tests on a samples x ions table."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats as st
from scipy.cluster import hierarchy
from sklearn.decomposition import PCA
from statsmodels.formula.api import ols
from statsmodels.stats.anova import anova_lm
from statsmodels.stats.multicomp import pairwise_tukeyhsd
from statsmodels.stats.multitest import multipletests


def prepare(
    samples: pd.DataFrame,
    max_missing: float = 0.5,
    impute: str = "half_min",
    transform: str = "none",
    scaling: str = "none",
) -> pd.DataFrame:
    """Missing values -> transformation -> scaling, MetaboAnalyst-style."""
    x = samples.astype(float).replace([np.inf, -np.inf], np.nan)
    x = x.loc[:, x.isna().mean() <= max_missing]
    x = x.loc[:, x.notna().any()]
    if impute == "half_min":
        pos_min = x.where(x > 0).min()
        x = x.fillna(pos_min / 2).fillna(0)
    elif impute == "median":
        x = x.fillna(x.median())
    elif impute == "zero":
        x = x.fillna(0)
    elif impute != "none":
        raise ValueError(f"Unknown impute '{impute}'")
    if transform == "log10":
        floor = x.where(x > 0).min().min()
        x = np.log10(x.clip(lower=(floor if pd.notna(floor) else 1e-6) / 2))
    elif transform == "sqrt":
        x = np.sqrt(x.clip(lower=0))
    elif transform != "none":
        raise ValueError(f"Unknown transform '{transform}'")
    sd = x.std(ddof=1).replace(0, np.nan)
    if scaling == "auto":
        x = (x - x.mean()) / sd
    elif scaling == "pareto":
        x = (x - x.mean()) / np.sqrt(sd)
    elif scaling == "range":
        x = (x - x.mean()) / (x.max() - x.min()).replace(0, np.nan)
    elif scaling != "none":
        raise ValueError(f"Unknown scaling '{scaling}'")
    return x.dropna(axis=1, how="all")


def _fdr(p: pd.Series) -> pd.Series:
    ok = p.notna()
    out = pd.Series(np.nan, index=p.index)
    if ok.any():
        out[ok] = multipletests(p[ok], method="fdr_bh")[1]
    return out


def ttest(
    x: pd.DataFrame,
    groups: pd.Series,
    a: str,
    b: str,
    paired: bool = False,
    equal_var: bool = False,
    nonparametric: bool = False,
    raw: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Two-group comparison per ion. Fold change is computed on ``raw`` (untransformed) values when given."""
    ga, gb = groups[groups == a].index, groups[groups == b].index
    if len(ga) < 2 or len(gb) < 2:
        raise ValueError(f"Each group needs at least 2 samples ({a}: {len(ga)}, {b}: {len(gb)})")
    if paired and len(ga) != len(gb):
        raise ValueError("Paired test needs equal group sizes in matching order")
    rows = []
    base = raw if raw is not None else x
    for ion in x.columns:
        va, vb = x.loc[ga, ion].to_numpy(), x.loc[gb, ion].to_numpy()
        if nonparametric:
            stat, p = (st.wilcoxon(va, vb) if paired else st.mannwhitneyu(va, vb, alternative="two-sided"))
        else:
            stat, p = st.ttest_rel(va, vb) if paired else st.ttest_ind(va, vb, equal_var=equal_var)
        ma, mb = base.loc[ga, ion].mean(), base.loc[gb, ion].mean()
        fc = mb / ma if pd.notna(ma) and ma != 0 else np.nan
        rows.append({"ion": ion, "statistic": stat, "p": p, "mean_a": ma, "mean_b": mb, "fold_change": fc})
    df = pd.DataFrame(rows).set_index("ion")
    df["log2_fc"] = np.log2(df["fold_change"].where(df["fold_change"] > 0))
    df["p_fdr"] = _fdr(df["p"])
    df["neg_log10_p"] = -np.log10(df["p"])
    return df.sort_values("p")


def anova_oneway(x: pd.DataFrame, groups: pd.Series, nonparametric: bool = False, posthoc: bool = True) -> dict:
    levels = [g for g in groups.dropna().unique()]
    if len(levels) < 2:
        raise ValueError("ANOVA needs at least 2 groups")
    rows, tukey = [], []
    for ion in x.columns:
        vals = [x.loc[groups[groups == g].index, ion].dropna().to_numpy() for g in levels]
        if any(len(v) < 2 for v in vals):
            continue
        stat, p = st.kruskal(*vals) if nonparametric else st.f_oneway(*vals)
        rows.append({"ion": ion, "statistic": stat, "p": p})
        if posthoc and not nonparametric:
            res = pairwise_tukeyhsd(x.loc[groups.index, ion].to_numpy(), groups.to_numpy())
            tbl = pd.DataFrame(res.summary().data[1:], columns=res.summary().data[0])
            tbl.insert(0, "ion", ion)
            tukey.append(tbl)
    if not rows:
        raise ValueError("Every group needs at least 2 samples")
    df = pd.DataFrame(rows).set_index("ion")
    df["p_fdr"] = _fdr(df["p"])
    return {"table": df.sort_values("p"), "posthoc": pd.concat(tukey, ignore_index=True) if tukey else pd.DataFrame()}


def anova_twoway(x: pd.DataFrame, meta: pd.DataFrame, factor_a: str, factor_b: str, interaction: bool = True) -> pd.DataFrame:
    """Two-way ANOVA (type II) per ion, e.g. condition x phase."""
    d = meta[[factor_a, factor_b]].astype(str).rename(columns={factor_a: "A", factor_b: "B"})
    if d["A"].nunique() < 2 or d["B"].nunique() < 2:
        raise ValueError("Both factors need at least 2 levels")
    formula = "y ~ C(A) * C(B)" if interaction else "y ~ C(A) + C(B)"
    rows = []
    for ion in x.columns:
        df = d.assign(y=x[ion].to_numpy())
        try:
            tbl = anova_lm(ols(formula, data=df).fit(), typ=2)
        except (ValueError, np.linalg.LinAlgError):
            continue
        row = {"ion": ion}
        for term, label in (("C(A)", factor_a), ("C(B)", factor_b), ("C(A):C(B)", f"{factor_a}:{factor_b}")):
            if term in tbl.index:
                row[f"F {label}"] = tbl.at[term, "F"]
                row[f"p {label}"] = tbl.at[term, "PR(>F)"]
        rows.append(row)
    out = pd.DataFrame(rows).set_index("ion")
    for c in [c for c in out.columns if c.startswith("p ")]:
        out[c.replace("p ", "p_fdr ")] = _fdr(out[c])
    return out


def pca(x: pd.DataFrame, n_components: int = 3) -> dict:
    n = max(1, min(n_components, x.shape[0] - 1, x.shape[1]))
    model = PCA(n_components=n)
    scores = model.fit_transform(x.to_numpy())
    pcs = [f"PC{i + 1}" for i in range(n)]
    return {
        "scores": pd.DataFrame(scores, index=x.index, columns=pcs),
        "loadings": pd.DataFrame(model.components_.T, index=x.columns, columns=pcs),
        "explained": pd.Series(model.explained_variance_ratio_, index=pcs),
    }


def correlation(x: pd.DataFrame, method: str = "pearson") -> pd.DataFrame:
    return x.corr(method=method)


def cluster_order(x: pd.DataFrame, method: str = "average", metric: str = "euclidean") -> dict:
    """Row and column orders for a clustered heatmap."""
    def order(m):
        if m.shape[0] < 2:
            return list(range(m.shape[0]))
        return list(hierarchy.leaves_list(hierarchy.linkage(m, method=method, metric=metric)))

    v = x.fillna(0).to_numpy()
    return {"rows": [x.index[i] for i in order(v)], "columns": [x.columns[i] for i in order(v.T)]}
