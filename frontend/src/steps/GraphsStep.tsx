import { useEffect, useMemo, useState } from "react";
import { api, Json } from "../api";
import type { StepProps } from "../App";
import Plot, { palette } from "../Plot";

type Ion = { column: string; label: string; mz: number; group: string | null };

export function useIons(session: string, version: number) {
  const [ions, setIons] = useState<Ion[]>([]);
  useEffect(() => {
    api.get(`/sessions/${session}/ions`).then(setIons).catch(() => setIons([]));
  }, [session, version]);
  return ions;
}

export function useSamples(session: string, version: number, enabled: boolean) {
  const [t, setT] = useState<Json>();
  useEffect(() => {
    if (enabled) api.get(`/sessions/${session}/samples`).then(setT).catch(() => setT(undefined));
  }, [session, version, enabled]);
  return t;
}

export function IonPicker({ ions, value, onChange, max = 8 }: { ions: Ion[]; value: string[]; onChange: (v: string[]) => void; max?: number }) {
  const [q, setQ] = useState("");
  const hits = ions.filter((i) => !value.includes(i.column) && i.label.toLowerCase().includes(q.toLowerCase())).slice(0, 12);
  return (
    <div className="picker">
      {value.map((c) => (
        <span key={c} className="chip" onClick={() => onChange(value.filter((v) => v !== c))}>
          {ions.find((i) => i.column === c)?.label ?? c} ×
        </span>
      ))}
      {value.length < max && (
        <span className="picker-input">
          <input placeholder="Add ion: m/z or compound" value={q} onChange={(e) => setQ(e.target.value)} />
          {q && (
            <span className="hits">
              {hits.map((h) => (
                <button key={h.column} onClick={() => { onChange([...value, h.column]); setQ(""); }}>{h.label}</button>
              ))}
            </span>
          )}
        </span>
      )}
    </div>
  );
}

const KINDS = ["Time series", "Box / bar by group", "Mass spectrum", "Group composition"] as const;

export default function GraphsStep({ session, study }: StepProps) {
  const ions = useIons(session, study.version);
  const table = useSamples(session, study.version, !!study.processed?.samples);
  const [kind, setKind] = useState<(typeof KINDS)[number]>("Time series");
  const [selected, setSelected] = useState<string[]>([]);
  const [title, setTitle] = useState("");
  const [yLabel, setYLabel] = useState("Concentration (ppbv)");
  const [logY, setLogY] = useState(false);
  const [groupBy, setGroupBy] = useState("condition");
  const [barMode, setBarMode] = useState<"box" | "bar">("box");
  const [errorBar, setErrorBar] = useState<"sd" | "se">("sd");
  const [ts, setTs] = useState<Json>();
  const days: string[] = study.measurement?.days ?? [];
  const [day, setDay] = useState<string>(days[0] ?? "");

  useEffect(() => {
    if (!selected.length && ions.length) {
      const top = [...ions].sort((a, b) => (b as Json).median - (a as Json).median).filter((i) => i.mz > 22).slice(0, 3);
      setSelected(top.map((i) => i.column));
    }
  }, [ions, selected.length]);

  useEffect(() => {
    if (kind === "Time series" && selected.length)
      api.get(`/sessions/${session}/timeseries?ions=${encodeURIComponent(selected.join("|"))}${day ? `&day=${day}` : ""}`).then(setTs).catch(() => setTs(undefined));
  }, [kind, selected, session, study.version, day]);

  const yaxis = { title: yLabel, type: logY ? "log" : "linear" };
  const plot = useMemo(() => {
    if (kind === "Time series" && ts) {
      const conds = [...new Set(ts.phases.map((p: Json) => p.condition))] as string[];
      return {
        data: ts.series.map((s: Json) => ({ x: ts.time, y: s.values, name: s.label, type: "scattergl", mode: "lines", line: { width: 1.2 } })),
        layout: {
          title: title || `Ion traces${day ? `, ${day}` : ""}${conds.length === 1 ? ` (${conds[0]})` : ""}`,
          yaxis,
          xaxis: { title: "Time" },
          shapes: ts.phases.map((p: Json, i: number) => ({
            type: "rect", xref: "x", yref: "paper", x0: p.start, x1: p.end, y0: 0, y1: 1, line: { width: 0 },
            fillcolor: palette[conds.indexOf(p.condition) % palette.length], opacity: i % 2 ? 0.06 : 0.12,
          })),
          annotations: (day ? ts.phases : []).map((p: Json) => ({ x: p.start, y: 1, xref: "x", yref: "paper", text: p.phase, showarrow: false, xanchor: "left", yanchor: "bottom", font: { size: 10 } })),
        },
      };
    }
    if (!table) return null;
    const idx = (c: string) => table.columns.findIndex((x: Json) => x.column === c);
    const meta: Json[] = table.metadata;
    const groups = [...new Set(meta.map((m) => String(m[groupBy])))];
    if (kind === "Box / bar by group") {
      const data = selected.flatMap((c, k): Json[] => {
        const j = idx(c);
        if (j < 0) return [];
        const label = table.columns[j].label;
        if (barMode === "box")
          return [{ type: "box", name: label, x: meta.map((m) => String(m[groupBy])), y: table.values.map((r: number[]) => r[j]), boxpoints: "all", jitter: 0.4, marker: { color: palette[k % 8] } }];
        const stats = groups.map((g) => {
          const v = table.values.filter((_: number[], i: number) => String(meta[i][groupBy]) === g).map((r: number[]) => r[j]).filter((x: number | null) => x != null);
          const mean = v.reduce((a: number, b: number) => a + b, 0) / v.length;
          const sd = Math.sqrt(v.reduce((a: number, b: number) => a + (b - mean) ** 2, 0) / Math.max(1, v.length - 1));
          return { mean, err: errorBar === "sd" ? sd : sd / Math.sqrt(v.length) };
        });
        return [{ type: "bar", name: label, x: groups, y: stats.map((s) => s.mean), error_y: { type: "data", array: stats.map((s) => s.err), visible: true }, marker: { color: palette[k % 8] } }];
      });
      return { data, layout: { title: title || `By ${groupBy}`, yaxis, xaxis: { title: groupBy }, boxmode: "group", barmode: "group" } };
    }
    if (kind === "Mass spectrum") {
      const data = groups.map((g, k) => {
        const rows = table.values.filter((_: number[], i: number) => String(meta[i][groupBy]) === g);
        const mean = table.columns.map((_: Json, j: number) => rows.reduce((a: number, r: number[]) => a + (r[j] ?? 0), 0) / rows.length);
        const mz = table.columns.map((c: Json) => ions.find((i) => i.column === c.column)?.mz);
        return { type: "bar", name: g, x: mz, y: mean, text: table.columns.map((c: Json) => c.label), hovertemplate: "%{text}<br>%{y:.3g}<extra>" + g + "</extra>", width: 0.3, marker: { color: palette[k % 8] } };
      });
      return { data, layout: { title: title || "Mean spectrum", yaxis, xaxis: { title: "m/z" }, barmode: "group" } };
    }
    if (kind === "Group composition") {
      const cgroups = [...new Set(ions.map((i) => i.group ?? "Unassigned"))];
      const data = cgroups.map((cg, k) => ({
        type: "bar",
        name: cg,
        x: groups,
        y: groups.map((g) => {
          const rows = table.values.filter((_: number[], i: number) => String(meta[i][groupBy]) === g);
          const cols = table.columns.map((c: Json, j: number) => [c, j]).filter(([c]: Json) => (ions.find((i) => i.column === c.column)?.group ?? "Unassigned") === cg);
          return rows.reduce((a: number, r: number[]) => a + cols.reduce((b: number, [, j]: Json) => b + Math.max(0, r[j] ?? 0), 0), 0) / rows.length;
        }),
        marker: { color: palette[k % 8] },
      }));
      return { data, layout: { title: title || "Composition by compound group", yaxis: { title: yLabel }, barmode: "stack", xaxis: { title: groupBy } } };
    }
    return null;
  }, [kind, ts, table, selected, groupBy, barMode, errorBar, title, yLabel, logY, ions, day]);

  const needsSamples = kind !== "Time series" && !table;
  return (
    <section>
      <h2>4. Graphs</h2>
      <div className="card">
        <div className="row">
          <select value={kind} onChange={(e) => setKind(e.target.value as Json)}>
            {KINDS.map((k) => <option key={k} disabled={k !== "Time series" && !study.processed?.samples}>{k}</option>)}
          </select>
          {kind === "Time series" && days.length > 1 && (
            <label>
              Day
              <select value={day} onChange={(e) => setDay(e.target.value)}>
                {days.map((d) => <option key={d}>{d}</option>)}
                <option value="">all days</option>
              </select>
            </label>
          )}
          {kind !== "Time series" && (
            <label>
              Group by
              <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
                <option value="condition">condition</option>
                <option value="phase">phase</option>
                <option value="date">date</option>
              </select>
            </label>
          )}
          {kind === "Box / bar by group" && (
            <>
              <select value={barMode} onChange={(e) => setBarMode(e.target.value as Json)}>
                <option value="box">box plot</option>
                <option value="bar">bar ± error</option>
              </select>
              {barMode === "bar" && (
                <select value={errorBar} onChange={(e) => setErrorBar(e.target.value as Json)}>
                  <option value="sd">SD</option>
                  <option value="se">SE</option>
                </select>
              )}
            </>
          )}
          <label>Title <input value={title} onChange={(e) => setTitle(e.target.value)} /></label>
          <label>Y label <input value={yLabel} onChange={(e) => setYLabel(e.target.value)} /></label>
          <label className="small"><input type="checkbox" checked={logY} onChange={(e) => setLogY(e.target.checked)} /> log y</label>
        </div>
        {(kind === "Time series" || kind === "Box / bar by group") && <IonPicker ions={ions} value={selected} onChange={setSelected} />}
        {kind !== "Time series" && study.corrections && <p className="muted small">Values after corrections: {study.corrections.chain_label}</p>}
      </div>
      {needsSamples ? <p className="muted">Run processing with a log sheet first.</p> : plot && <Plot data={plot.data} layout={plot.layout} filename={kind.replace(/\W+/g, "-").toLowerCase()} height={480} />}
    </section>
  );
}
