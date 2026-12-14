import { useEffect, useState } from "react";
import { api, Json } from "./api";
import UploadStep from "./steps/UploadStep";
import ProcessStep from "./steps/ProcessStep";
import CorrectionsStep from "./steps/CorrectionsStep";
import GraphsStep from "./steps/GraphsStep";
import StatsStep from "./steps/StatsStep";

const STEPS = ["Upload", "Process", "Corrections", "Graphs", "Statistics"] as const;
type Step = (typeof STEPS)[number];

export type StudyState = {
  measurement?: Json;
  peaklist?: Json;
  logsheet?: Json;
  matching?: Json;
  processed?: Json;
  corrections?: Json;
  version: number; // bumps whenever the sample table changes
};

export default function App() {
  const [session, setSession] = useState<string>();
  const [step, setStep] = useState<Step>("Upload");
  const [study, setStudy] = useState<StudyState>({ version: 0 });
  const [error, setError] = useState<string>();

  useEffect(() => {
    api.post("/sessions", {}).then((r) => setSession(r.session)).catch((e) => setError(e.message));
  }, []);

  const update = (patch: Partial<StudyState>) => setStudy((s) => ({ ...s, ...patch, version: s.version + 1 }));
  const ready: Record<Step, boolean> = {
    Upload: true,
    Process: !!study.measurement,
    Corrections: !!study.processed?.samples,
    Graphs: !!study.measurement,
    Statistics: !!study.processed?.samples,
  };

  if (!session) return <div className="shell">{error ? <p className="error">{error}</p> : <p>Starting session…</p>}</div>;
  const props = { session, study, update, onError: setError };

  return (
    <div className="shell">
      <header>
        <h1>PTR-MS Analyst</h1>
        <p className="muted">From PTR-MS peak tables to corrected concentrations, graphs and statistics. Guest data is deleted after 24 h.</p>
      </header>
      <nav className="steps">
        {STEPS.map((s, i) => (
          <button key={s} className={s === step ? "active" : ""} disabled={!ready[s]} onClick={() => setStep(s)}>
            <span className="num">{i + 1}</span> {s}
          </button>
        ))}
      </nav>
      {error && (
        <p className="error" onClick={() => setError(undefined)}>
          {error} <span className="muted">(click to dismiss)</span>
        </p>
      )}
      <main>
        {step === "Upload" && <UploadStep {...props} next={() => setStep("Process")} />}
        {step === "Process" && <ProcessStep {...props} next={() => setStep("Corrections")} />}
        {step === "Corrections" && <CorrectionsStep {...props} next={() => setStep("Graphs")} />}
        {step === "Graphs" && <GraphsStep {...props} />}
        {step === "Statistics" && <StatsStep {...props} />}
      </main>
    </div>
  );
}

export type StepProps = {
  session: string;
  study: StudyState;
  update: (p: Partial<StudyState>) => void;
  onError: (msg: string | undefined) => void;
  next?: () => void;
};
