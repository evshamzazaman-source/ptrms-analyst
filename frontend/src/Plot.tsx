import { useRef } from "react";
import Plotly from "plotly.js-dist-min";
import createPlotlyComponent from "react-plotly.js/factory";

const PlotComponent = createPlotlyComponent(Plotly);

export const palette = ["#2a6fdb", "#e0782f", "#2e9e6b", "#c2416b", "#7b5cc4", "#8c7a2b", "#3a9bb5", "#6b6b6b"];

type Props = { data: unknown[]; layout?: Record<string, unknown>; filename?: string; height?: number };

/** Interactive Plotly chart with PNG (3x) and SVG download buttons. */
export default function Plot(props: Props) {
  const gd = useRef<HTMLElement | null>(null);
  const name = props.filename ?? "ptrms-plot";
  const download = (format: "png" | "svg") =>
    gd.current && Plotly.downloadImage(gd.current, { format, filename: name, scale: format === "png" ? 3 : 1, width: 1000, height: props.height ?? 420 });
  return (
    <div className="plot">
      <PlotComponent
        data={props.data}
        layout={{
          autosize: true,
          height: props.height ?? 420,
          margin: { l: 64, r: 24, t: 44, b: 56 },
          font: { family: "Inter, system-ui, sans-serif", size: 13 },
          colorway: palette,
          ...props.layout,
        }}
        config={{ responsive: true, displaylogo: false }}
        onInitialized={(_: unknown, el: HTMLElement) => (gd.current = el)}
        onUpdate={(_: unknown, el: HTMLElement) => (gd.current = el)}
        useResizeHandler
        style={{ width: "100%" }}
      />
      <div className="plot-actions">
        <button className="link" onClick={() => download("png")}>PNG</button>
        <button className="link" onClick={() => download("svg")}>SVG</button>
      </div>
    </div>
  );
}
