import { useState } from "react";
import { api, Json } from "../api";
import type { StepProps } from "../App";

type Corr = {
  id: number;
  type: string;
  name: string;
  enabled: boolean;
  perSample: boolean;
  value?: number;
  values: Record<string, number | undefined>;
  reference?: string; // oxygen: "13 %" | "10 %" | number as string
  ambient?: number;
  q_sample?: number;
  q_dilution?: number;
  useFlows?: boolean;
  refColumn?: string;
  refEquals?: string;
  field?: string;
  k_default?: number;
  expression?: string;
  short?: string;
  description?: string;
  scopeMode: "all" | "groups" | "columns";
  scopeList: string;
};

const TYPES: Record<string, { label: string; help: string; valueLabel?: string }> = {
  moisture: { label: "Moisture (wet → dry)", help: "C_dry = C_wet / (1 − H2O/100)", valueLabel: "H2O (vol %)" },
  oxygen: { label: "Oxygen reference", help: "C_ref = C × (O2_ambient − O2_ref) / (O2_ambient − O2_meas)", valueLabel: "Measured O2 (%)" },
  dilution: { label: "Dilution ratio", help: "C × DR, with DR = (Q_sample + Q_dilution) / Q_sample", valueLabel: "Dilution ratio" },
  background: { label: "Background subtraction", help: "Subtracts the mean of the chosen blank samples" },
  k_rate: { label: "Rate-constant recalculation", help: "C × k_default / k_compound (from the peak list)" },
  lod: { label: "Detection limit filter", help: "Values below 3σ of blank samples → LOD/2" },
  factor: { label: "Custom factor", help: "C × value", valueLabel: "Factor" },
  offset: { label: "Custom offset", help: "C + value", valueLabel: "Offset" },
  formula: { label: "Custom formula", help: "Any expression of C and numeric metadata, e.g. C * (273.15 + T) / 273.15" },
};

let nextId = 1;
const make = (type: string): Corr => ({
  id: nextId++,
  type,
  name: TYPES[type].label,
  enabled: true,
  perSample: false,
  values: {},
  reference: type === "oxygen" ? "13 %" : undefined,
  ambient: 20.9,
  k_default: 2.0,
  field: "k_120Td",
  refColumn: "phase",
  scopeMode: "all",
  scopeList: "",
});

export default function CorrectionsStep({ session, study, update, onError, next }: StepProps) {
  const [chain, setChain] = useState<Corr[]>(() => ["moisture", "oxygen", "dilution"].map(make));
  const [busy, setBusy] = useState(false);
  const samples: Json[] = study.processed?.metadata ?? [];
  const groups: string[] = study.peaklist?.groups ?? [];
  const kFields: string[] = study.peaklist?.k_rate_fields ?? [];

  const set = (id: number, patch: Partial<Corr>) => setChain((c) => c.map((x) => (x.id === id ? { ...x, ...patch } : x)));
  const move = (i: number, d: number) =>
    setChain((c) => {
      const n = [...c];
      const j = i + d;
      if (j < 0 || j >= n.length) return c;
      [n[i], n[j]] = [n[j], n[i]];
      return n;
    });

  const apply = async () => {
    setBusy(true);
    onError(undefined);
    try {
      const perSample: Record<string, Record<string, number | undefined>> = {};
      const specs = chain.map((c) => {
        const spec: Json = { type: c.type, name: c.name, enabled: c.enabled, description: c.description, short: c.short || undefined };
        if (TYPES[c.type].valueLabel && !(c.type === "dilution" && c.useFlows)) {
          if (c.perSample) {
            const col = `v${c.id}_${c.type}`;
            perSample[col] = c.values;
            spec.value_column = col;
          } else spec.value = c.value;
        }
        if (c.type === "oxygen") {
          spec.reference = c.reference === "13 %" || c.reference === "10 %" ? c.reference : Number(c.reference);
          spec.ambient = c.ambient;
        }
        if (c.type === "dilution" && c.useFlows) Object.assign(spec, { q_sample: c.q_sample, q_dilution: c.q_dilution });
        if (c.type === "background" || c.type === "lod") spec.reference_samples = { column: c.refColumn, equals: c.refEquals };
        if (c.type === "k_rate") Object.assign(spec, { field: c.field, k_default: c.k_default });
        if (c.type === "formula") spec.expression = c.expression;
        const list = c.scopeList.split(",").map((s) => s.trim()).filter(Boolean);
        if (c.scopeMode === "groups") spec.scope = { groups: list };
        if (c.scopeMode === "columns") spec.scope = { columns: list };
        return spec;
      });
      if (Object.keys(perSample).length) await api.post(`/sessions/${session}/metadata`, { values: perSample });
      update({ corrections: await api.post(`/sessions/${session}/corrections`, { chain: specs }) });
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <h2>3. Corrections</h2>
      <p className="muted">Applied in this order to every phase sample. Name each step; names appear in exported column headers and the report.</p>
      {chain.map((c, i) => (
        <div key={c.id} className={`card corr ${c.enabled ? "" : "off"}`}>
          <div className="row">
            <span className="num">{i + 1}</span>
            <input className="name" value={c.name} onChange={(e) => set(c.id, { name: e.target.value })} />
            <span className="muted small">{TYPES[c.type].help}</span>
            <span className="spacer" />
            <label className="small"><input type="checkbox" checked={c.enabled} onChange={(e) => set(c.id, { enabled: e.target.checked })} /> on</label>
            <button className="link" onClick={() => move(i, -1)}>↑</button>
            <button className="link" onClick={() => move(i, 1)}>↓</button>
            <button className="link" onClick={() => setChain(chain.filter((x) => x.id !== c.id))}>remove</button>
          </div>

          <div className="row">
            {c.type === "oxygen" && (
              <>
                <label>
                  Reference O2
                  <select
                    value={c.reference === "13 %" || c.reference === "10 %" ? c.reference : "custom"}
                    onChange={(e) => set(c.id, { reference: e.target.value === "custom" ? "6" : e.target.value })}
                  >
                    <option>13 %</option>
                    <option>10 %</option>
                    <option value="custom">custom</option>
                  </select>
                </label>
                {c.reference !== "13 %" && c.reference !== "10 %" && (
                  <label>Custom % <input type="number" value={c.reference} onChange={(e) => set(c.id, { reference: e.target.value })} /></label>
                )}
                <label>Ambient O2 % <input type="number" step="0.1" value={c.ambient} onChange={(e) => set(c.id, { ambient: +e.target.value })} /></label>
              </>
            )}
            {c.type === "dilution" && (
              <label className="small"><input type="checkbox" checked={!!c.useFlows} onChange={(e) => set(c.id, { useFlows: e.target.checked })} /> from flows</label>
            )}
            {c.type === "dilution" && c.useFlows && (
              <>
                <label>Q sample <input type="number" value={c.q_sample ?? ""} onChange={(e) => set(c.id, { q_sample: +e.target.value })} /></label>
                <label>Q dilution <input type="number" value={c.q_dilution ?? ""} onChange={(e) => set(c.id, { q_dilution: +e.target.value })} /></label>
              </>
            )}
            {TYPES[c.type].valueLabel && !(c.type === "dilution" && c.useFlows) && (
              <>
                <label className="small">
                  <input type="checkbox" checked={c.perSample} onChange={(e) => set(c.id, { perSample: e.target.checked })} /> per sample
                </label>
                {!c.perSample && (
                  <label>
                    {TYPES[c.type].valueLabel} <input type="number" step="any" value={c.value ?? ""} onChange={(e) => set(c.id, { value: e.target.value === "" ? undefined : +e.target.value })} />
                  </label>
                )}
              </>
            )}
            {(c.type === "background" || c.type === "lod") && (
              <>
                <label>
                  Blank samples where
                  <select value={c.refColumn} onChange={(e) => set(c.id, { refColumn: e.target.value })}>
                    <option value="phase">phase</option>
                    <option value="condition">condition</option>
                    <option value="date">date</option>
                  </select>
                </label>
                <label>= <input value={c.refEquals ?? ""} placeholder="e.g. B1" onChange={(e) => set(c.id, { refEquals: e.target.value })} /></label>
              </>
            )}
            {c.type === "k_rate" && (
              <>
                <label>
                  Drift field
                  <select value={c.field} onChange={(e) => set(c.id, { field: e.target.value })}>
                    {kFields.map((f) => <option key={f} value={f}>{f.replace("k_", "")}</option>)}
                  </select>
                </label>
                <label>k used in export (10⁻⁹ cm³/s) <input type="number" step="0.1" value={c.k_default} onChange={(e) => set(c.id, { k_default: +e.target.value })} /></label>
              </>
            )}
            {c.type === "formula" && (
              <>
                <label className="grow">Expression <input className="grow" value={c.expression ?? ""} placeholder="C * 1.05" onChange={(e) => set(c.id, { expression: e.target.value })} /></label>
                <label>Short label <input value={c.short ?? ""} placeholder="line loss" onChange={(e) => set(c.id, { short: e.target.value })} /></label>
              </>
            )}
            <label>
              Applies to
              <select value={c.scopeMode} onChange={(e) => set(c.id, { scopeMode: e.target.value as Corr["scopeMode"] })}>
                <option value="all">all ions</option>
                <option value="groups" disabled={!groups.length}>compound groups</option>
                <option value="columns">listed ion columns</option>
              </select>
            </label>
            {c.scopeMode !== "all" && (
              <input className="grow" value={c.scopeList} placeholder={c.scopeMode === "groups" ? groups.slice(0, 3).join(", ") : "comma-separated column names"} onChange={(e) => set(c.id, { scopeList: e.target.value })} />
            )}
          </div>

          {c.perSample && TYPES[c.type].valueLabel && (
            <div className="scroll short">
              <table>
                <thead><tr><th>Sample</th><th>{TYPES[c.type].valueLabel}</th></tr></thead>
                <tbody>
                  {samples.map((s) => (
                    <tr key={s.sample_id}>
                      <td>{s.sample_id}</td>
                      <td>
                        <input type="number" step="any" value={c.values[s.sample_id] ?? ""} onChange={(e) => set(c.id, { values: { ...c.values, [s.sample_id]: e.target.value === "" ? undefined : +e.target.value } })} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ))}

      <div className="row">
        <select value="" onChange={(e) => e.target.value && setChain([...chain, make(e.target.value)])}>
          <option value="">+ Add correction…</option>
          {Object.entries(TYPES).map(([k, t]) => <option key={k} value={k}>{t.label}</option>)}
        </select>
        <button className="primary" disabled={busy} onClick={apply}>{busy ? "Applying…" : "Apply corrections"}</button>
        <a href={`/api/sessions/${session}/export/samples.csv`} className="button">Download sample table (CSV)</a>
      </div>

      {study.corrections && (
        <div className="card">
          <h3>Applied: {study.corrections.chain_label || "none"}</h3>
          <ul className="facts">
            {study.corrections.log.map((l: Json, i: number) => (
              <li key={i} className={l.warning ? "warn" : ""}>
                {l.applied ? "✓" : "–"} {l.name} {l.applied ? `(${l.short}, ${l.ions} ions)` : "(off)"} {l.warning ?? ""}
              </li>
            ))}
          </ul>
          <button className="primary" onClick={next}>Continue to graphs</button>
        </div>
      )}
    </section>
  );
}
