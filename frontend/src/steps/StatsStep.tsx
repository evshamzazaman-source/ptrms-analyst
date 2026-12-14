import { useState } from "react";
import { api, Json } from "../api";
import type { StepProps } from "../App";
import Plot, { palette } from "../Plot";
import { useSamples } from "./GraphsStep";

const TESTS = {
  ttest: "t-test (two groups)",
  anova1: "One-way ANOVA",
  anova2: "Two-way ANOVA",
  pca: "PCA",
  correlation: "Correlation matrix",
  heatmap: "Clustered heatmap",
} as const;
type Test = keyof typeof TESTS;

function download(rows: Json[], name: string) {
  if (!rows?.length) return;
  const cols = Object.keys(rows[0]);
  const csv = [cols.join(","), ...rows.map((r) => cols.map((c) => JSON.stringify(r[c] ?? "")).join(","))].join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  a.download = `${name}.csv`;
  a.click();
}

const fmt = (v: unknown) => (typeof v === "number" ? (Math.abs(v) < 1e-3 && v !== 0 ? v.toExponential(2) : v.toPrecision(4)) : String(v ?? ""));

function ResultTable({ rows, name, limit = 50 }: { rows: Json[]; name: string; limit?: number }) {
  if (!rows?.length) return null;
  const cols = Object.keys(rows[0]);
  return (
    <div className="card">
      <div className="row">
        <h3>{rows.length} rows</h3>
        <span className="spacer" />
        <button onClick={() => download(rows, name)}>Download CSV</button>
      </div>
      <div className="scroll">
        <table>
          <thead><tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>{rows.slice(0, limit).map((r, i) => <tr key={i}>{cols.map((c) => <td key={c}>{fmt(r[c])}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </div>
  );
}

export default function StatsStep({ session, study, onError }: StepProps) {
  const table = useSamples(session, study.version, true);
  const [test, setTest] = useState<Test>("pca");
  const [prep, setPrep] = useState({ transform: "log10", scaling: "auto", impute: "half_min", max_missing: 0.5 });
  const [factor, setFactor] = useState("condition");
  const [factorB, setFactorB] = useState("phase");
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [nonparametric, setNonparametric] = useState(false);
  const [paired, setPaired] = useState(false);
  const [alpha, setAlpha] = useState(0.05);
  const [result, setResult] = useState<Json>();
  const [busy, setBusy] = useState(false);

  const levels = (f: string): string[] => (table ? [...new Set(table.metadata.map((m: Json) => String(m[f])))] as string[] : []);

  const run = async () => {
    setBusy(true);
    onError(undefined);
    try {
      const r = await api.post(`/sessions/${session}/stats`, {
        test, prep, factor, factor_b: factorB, group_a: a || levels(factor)[0], group_b: b || levels(factor)[1], nonparametric, paired, n_components: 3,
      });
      setResult({ test, ...r });
    } catch (e) {
      onError((e as Error).message);
      setResult(undefined);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <h2>5. Statistics</h2>
      <div className="card">
        <div className="row">
          <select value={test} onChange={(e) => { setTest(e.target.value as Test); setResult(undefined); }}>
            {Object.entries(TESTS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <label>Transform
            <select value={prep.transform} onChange={(e) => setPrep({ ...prep, transform: e.target.value })}>
              <option value="none">none</option><option value="log10">log10</option><option value="sqrt">square root</option>
            </select>
          </label>
          <label>Scaling
            <select value={prep.scaling} onChange={(e) => setPrep({ ...prep, scaling: e.target.value })}>
              <option value="none">none</option><option value="auto">autoscale</option><option value="pareto">Pareto</option><option value="range">range</option>
            </select>
          </label>
          <label>Missing values
            <select value={prep.impute} onChange={(e) => setPrep({ ...prep, impute: e.target.value })}>
              <option value="half_min">½ minimum</option><option value="median">median</option><option value="zero">zero</option>
            </select>
          </label>
        </div>
        {test !== "pca" && test !== "correlation" && test !== "heatmap" && (
          <div className="row">
            <label>{test === "anova2" ? "Factor A" : "Compare by"}
              <select value={factor} onChange={(e) => { setFactor(e.target.value); setA(""); setB(""); }}>
                <option value="condition">condition</option><option value="phase">phase</option><option value="date">date</option>
              </select>
            </label>
            {test === "anova2" && (
              <label>Factor B
                <select value={factorB} onChange={(e) => setFactorB(e.target.value)}>
                  <option value="phase">phase</option><option value="condition">condition</option><option value="date">date</option>
                </select>
              </label>
            )}
            {test === "ttest" && (
              <>
                <label>Group A <select value={a || levels(factor)[0]} onChange={(e) => setA(e.target.value)}>{levels(factor).map((l) => <option key={l}>{l}</option>)}</select></label>
                <label>Group B <select value={b || levels(factor)[1]} onChange={(e) => setB(e.target.value)}>{levels(factor).map((l) => <option key={l}>{l}</option>)}</select></label>
                <label className="small"><input type="checkbox" checked={paired} onChange={(e) => setPaired(e.target.checked)} /> paired</label>
              </>
            )}
            {test !== "anova2" && <label className="small"><input type="checkbox" checked={nonparametric} onChange={(e) => setNonparametric(e.target.checked)} /> non-parametric</label>}
            <label>FDR α <input type="number" step="0.01" value={alpha} onChange={(e) => setAlpha(+e.target.value)} /></label>
          </div>
        )}
        <button className="primary" disabled={busy || !table} onClick={run}>{busy ? "Running…" : "Run"}</button>
        {table && <span className="muted small"> {table.index.length} samples × {table.columns.length} ions{study.corrections ? `, corrected (${study.corrections.chain_label})` : ""}</span>}
      </div>
      {result && <Results r={result} alpha={alpha} />}
    </section>
  );
}

function Results({ r, alpha }: { r: Json; alpha: number }) {
  if (r.test === "ttest") {
    const sig = r.table.filter((x: Json) => x.p_fdr != null && x.p_fdr < alpha);
    return (
      <>
        <p><b>{sig.length}</b> of {r.table.length} ions differ at FDR &lt; {alpha}.</p>
        <Plot
          filename="volcano"
          data={[{
            type: "scatter", mode: "markers", x: r.table.map((x: Json) => x.log2_fc), y: r.table.map((x: Json) => x.neg_log10_p), text: r.table.map((x: Json) => x.ion),
            marker: { color: r.table.map((x: Json) => (x.p_fdr < alpha ? (x.log2_fc > 0 ? palette[3] : palette[0]) : "#bbb")), size: 8 },
            hovertemplate: "%{text}<br>log2 FC %{x:.2f}<br>-log10 p %{y:.2f}<extra></extra>",
          }]}
          layout={{ title: "Volcano plot", xaxis: { title: "log2 fold change (B / A)" }, yaxis: { title: "-log10 p" } }}
        />
        <ResultTable rows={r.table} name="ttest" />
      </>
    );
  }
  if (r.test === "anova1") {
    const sig = r.table.filter((x: Json) => x.p_fdr < alpha);
    return (
      <>
        <p><b>{sig.length}</b> of {r.table.length} ions differ between groups at FDR &lt; {alpha}.</p>
        <ResultTable rows={r.table} name="anova" />
        {r.posthoc?.length > 0 && <><h3>Tukey HSD post-hoc</h3><ResultTable rows={r.posthoc} name="tukey" /></>}
      </>
    );
  }
  if (r.test === "anova2") return <ResultTable rows={r.table} name="anova2" />;
  if (r.test === "pca") {
    const ev = r.explained;
    const groups = [...new Set(r.metadata.map((m: Json) => m.condition))] as string[];
    const pct = (k: string) => `${k} (${((ev[k] ?? 0) * 100).toFixed(1)} %)`;
    const top = [...r.loadings].sort((x: Json, y: Json) => Math.hypot(y.PC1, y.PC2 ?? 0) - Math.hypot(x.PC1, x.PC2 ?? 0)).slice(0, 15);
    return (
      <>
        <div className="grid2">
          <Plot
            filename="pca-scores"
            data={groups.map((g, k) => {
              const rows = r.scores.filter((_: Json, i: number) => r.metadata[i].condition === g);
              return {
                type: "scatter", mode: "markers+text", name: g, x: rows.map((s: Json) => s.PC1), y: rows.map((s: Json) => s.PC2),
                text: rows.map((s: Json) => r.metadata.find((m: Json) => m.sample_id === s.sample_id)?.phase), textposition: "top center",
                marker: { size: 10, color: palette[k % 8] },
              };
            })}
            layout={{ title: "PCA scores", xaxis: { title: pct("PC1") }, yaxis: { title: pct("PC2") } }}
          />
          <Plot
            filename="pca-loadings"
            data={[{ type: "scatter", mode: "markers+text", x: top.map((l: Json) => l.PC1), y: top.map((l: Json) => l.PC2), text: top.map((l: Json) => l.ion), textposition: "top center", textfont: { size: 10 }, marker: { color: palette[1] } }]}
            layout={{ title: "Top 15 loadings", xaxis: { title: "PC1 loading" }, yaxis: { title: "PC2 loading" } }}
          />
        </div>
        <Plot filename="scree" height={280} data={[{ type: "bar", x: Object.keys(ev), y: Object.values(ev).map((v) => (v as number) * 100) }]} layout={{ title: "Explained variance", yaxis: { title: "%" } }} />
        <ResultTable rows={r.loadings} name="pca-loadings" />
      </>
    );
  }
  if (r.test === "correlation")
    return <Plot filename="correlation" height={700} data={[{ type: "heatmap", z: r.matrix, x: r.labels, y: r.labels, colorscale: "RdBu", reversescale: true, zmin: -1, zmax: 1 }]} layout={{ title: "Correlation", xaxis: { showticklabels: false }, yaxis: { showticklabels: false } }} />;
  if (r.test === "heatmap")
    return <Plot filename="heatmap" height={600} data={[{ type: "heatmap", z: r.matrix, x: r.columns, y: r.rows, colorscale: "RdBu", reversescale: true, zmid: 0 }]} layout={{ title: "Clustered heatmap (scaled values)", xaxis: { showticklabels: false }, margin: { l: 180 } }} />;
  return null;
}
