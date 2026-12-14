import { useState } from "react";
import { api, Json } from "../api";
import type { StepProps } from "../App";

export default function ProcessStep({ session, study, update, onError, next }: StepProps) {
  const [tolerance, setTolerance] = useState(0.005);
  const [unit, setUnit] = useState("Da");
  const [overrides, setOverrides] = useState<Record<string, boolean>>({});
  const [opts, setOpts] = useState({ interval: "2s", method: "mean", phase_stat: "mean", trim_start_s: 0, trim_end_s: 0, exclude: "" });
  const [busy, setBusy] = useState(false);
  const [showAll, setShowAll] = useState(false);

  const runMatch = async (ov = overrides) => {
    try {
      update({ matching: await api.post(`/sessions/${session}/match`, { tolerance, unit, overrides: ov }) });
    } catch (e) {
      onError((e as Error).message);
    }
  };

  const runProcess = async () => {
    setBusy(true);
    onError(undefined);
    try {
      const r = await api.post(`/sessions/${session}/process`, {
        ...opts,
        exclude_notes: opts.exclude.split(",").map((s) => s.trim()).filter(Boolean),
      });
      update({ processed: r, corrections: undefined });
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const mt = study.matching;
  const rows: Json[] = mt ? (showAll ? mt.table : mt.table.filter((r: Json) => r.matched)) : [];

  return (
    <section>
      <h2>2. Process</h2>
      {study.peaklist && (
        <div className="card">
          <h3>Match ions to the peak list</h3>
          <div className="row">
            <label>
              Tolerance <input type="number" step="0.001" value={tolerance} onChange={(e) => setTolerance(+e.target.value)} />
            </label>
            <select value={unit} onChange={(e) => setUnit(e.target.value)}>
              <option value="Da">Da</option>
              <option value="ppm">ppm</option>
            </select>
            <button onClick={() => runMatch()}>Match</button>
            {mt && (
              <span>
                <b>{mt.matched}</b> of {mt.total} ions matched
              </span>
            )}
          </div>
          {mt && (
            <>
              <label className="small">
                <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> show unmatched ions too
              </label>
              <div className="scroll">
                <table>
                  <thead>
                    <tr><th>Measured m/z</th><th>Peak list m/z</th><th>Δ (mDa)</th><th>Compound</th><th>Group</th><th>Accept</th></tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.column}>
                        <td>{r.mz.toFixed(3)}</td>
                        <td>{r.ref_mz?.toFixed(3)}</td>
                        <td>{r.delta != null ? (r.delta * 1000).toFixed(1) : ""}</td>
                        <td>{r.compound ?? ""}</td>
                        <td>{r.group ?? ""}</td>
                        <td>
                          {r.matched || overrides[r.column] === false ? (
                            <input
                              type="checkbox"
                              checked={overrides[r.column] !== false}
                              onChange={(e) => {
                                const ov = { ...overrides, [r.column]: e.target.checked };
                                setOverrides(ov);
                                runMatch(ov);
                              }}
                            />
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      )}

      <div className="card">
        <h3>Time resampling and phase averaging</h3>
        <div className="row">
          <label>
            Interval
            <select value={opts.interval} onChange={(e) => setOpts({ ...opts, interval: e.target.value })}>
              {["1s", "2s", "5s", "10s", "30s", "1min", "5min"].map((v) => <option key={v}>{v}</option>)}
            </select>
          </label>
          <label>
            Method
            <select value={opts.method} onChange={(e) => setOpts({ ...opts, method: e.target.value })}>
              <option value="mean">mean</option>
              <option value="median">median</option>
              <option value="interpolate">interpolate</option>
            </select>
          </label>
          {study.logsheet && (
            <>
              <label>
                Phase value
                <select value={opts.phase_stat} onChange={(e) => setOpts({ ...opts, phase_stat: e.target.value })}>
                  <option value="mean">mean</option>
                  <option value="median">median</option>
                </select>
              </label>
              <label>
                Skip first (s) <input type="number" value={opts.trim_start_s} onChange={(e) => setOpts({ ...opts, trim_start_s: +e.target.value })} />
              </label>
              <label>
                Skip last (s) <input type="number" value={opts.trim_end_s} onChange={(e) => setOpts({ ...opts, trim_end_s: +e.target.value })} />
              </label>
              <label>
                Exclude days noted <input placeholder="e.g. Outlier" value={opts.exclude} onChange={(e) => setOpts({ ...opts, exclude: e.target.value })} />
              </label>
            </>
          )}
        </div>
        <button className="primary" disabled={busy} onClick={runProcess}>
          {busy ? "Processing…" : "Run processing"}
        </button>
        {study.processed && (
          <p>
            {study.processed.resampled_rows.toLocaleString()} resampled rows
            {study.processed.samples ? `, ${study.processed.samples} phase samples` : ""}. {study.processed.message ?? ""}
          </p>
        )}
        {study.processed?.metadata?.length > 0 && (
          <div className="scroll">
            <table>
              <thead><tr><th>Sample</th><th>Condition</th><th>Phase</th><th>Points</th><th>Note</th></tr></thead>
              <tbody>
                {study.processed.metadata.map((m: Json) => (
                  <tr key={m.sample_id}><td>{m.sample_id}</td><td>{m.condition}</td><td>{m.phase}</td><td>{m.n_points}</td><td>{m.note}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <button className="primary" disabled={!study.processed?.samples} onClick={next}>
        Continue to corrections
      </button>
    </section>
  );
}
