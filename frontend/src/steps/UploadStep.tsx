import { useEffect, useState } from "react";
import { api, Json } from "../api";
import type { StepProps } from "../App";

export default function UploadStep({ session, study, update, onError, next }: StepProps) {
  const [instruments, setInstruments] = useState<Json[]>([]);
  const [instrument, setInstrument] = useState("ionicon");
  const [busy, setBusy] = useState<string>();

  useEffect(() => {
    api.get("/instruments").then(setInstruments).catch((e) => onError(e.message));
  }, [onError]);

  const send = async (kind: "measurement" | "peaklist" | "logsheet", file?: File) => {
    if (!file) return;
    setBusy(kind);
    onError(undefined);
    try {
      const r = await api.upload(`/sessions/${session}/${kind}`, file, kind === "measurement" ? { instrument } : {});
      update({ [kind]: { ...r, filename: file.name }, ...(kind === "measurement" ? { processed: undefined, corrections: undefined } : {}) });
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(undefined);
    }
  };

  const selected = instruments.find((i) => i.id === instrument);
  const m = study.measurement, p = study.peaklist, l = study.logsheet;

  return (
    <section>
      <h2>1. Upload a study</h2>
      <p className="muted">A study is a measurement export plus, optionally, a peak list (compounds, groups, k-rates) and a log sheet (conditions and phase times).</p>

      <div className="card">
        <h3>Instrument</h3>
        <select value={instrument} onChange={(e) => setInstrument(e.target.value)}>
          {instruments.map((i) => (
            <option key={i.id} value={i.id} disabled={!i.available}>
              {i.label}
            </option>
          ))}
        </select>
        {selected && (
          <p className="muted small">
            Available for this file type: {selected.supports.length ? selected.supports.join(", ").replaceAll("_", " ") : "not yet"}
          </p>
        )}
      </div>

      <div className="grid3">
        <FileCard title="Measurement export" hint="Ionicon .txt/.csv with AbsTime and ion columns" busy={busy === "measurement"} onFile={(f) => send("measurement", f)}>
          {m && (
            <ul className="facts">
              <li>{m.filename}</li>
              <li>{m.rows.toLocaleString()} rows, {m.ions} ions</li>
              <li>{m.days.length} days: {m.days.join(", ")}</li>
              <li>Median interval {m.median_interval_s.toFixed(2)} s</li>
            </ul>
          )}
        </FileCard>
        <FileCard title="Peak list (optional)" hint="m/z, ion formula, compound, group, kRate columns" busy={busy === "peaklist"} onFile={(f) => send("peaklist", f)}>
          {p && (
            <ul className="facts">
              <li>{p.filename}</li>
              <li>{p.ions} ions, {p.groups.length} groups</li>
              <li>k-rates: {p.k_rate_fields.join(", ") || "none"}</li>
            </ul>
          )}
        </FileCard>
        <FileCard title="Log sheet (optional)" hint="Date, Condition, B1_start, B1_end, …" busy={busy === "logsheet"} onFile={(f) => send("logsheet", f)}>
          {l && (
            <ul className="facts">
              <li>{l.filename}</li>
              <li>{l.phases} phases on {l.days.length} days</li>
              <li>Conditions: {l.conditions.join(", ")}</li>
              {m && <li>Days with data: {l.days_with_data.length ? l.days_with_data.join(", ") : "none — check dates"}</li>}
              {l.notes.map((n: Json) => (
                <li key={n.date} className="warn">
                  {n.date} {n.condition}: {n.note}
                </li>
              ))}
            </ul>
          )}
        </FileCard>
      </div>
      <button className="primary" disabled={!m} onClick={next}>
        Continue to processing
      </button>
    </section>
  );
}

function FileCard(props: { title: string; hint: string; busy: boolean; onFile: (f?: File) => void; children?: React.ReactNode }) {
  return (
    <div className="card">
      <h3>{props.title}</h3>
      <p className="muted small">{props.hint}</p>
      <input type="file" accept=".txt,.csv,.tsv,.xlsx,.xls" onChange={(e) => props.onFile(e.target.files?.[0])} />
      {props.busy && <p className="muted">Reading…</p>}
      {props.children}
    </div>
  );
}
