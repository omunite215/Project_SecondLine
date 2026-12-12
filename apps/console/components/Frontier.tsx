// OM-22 MET-12: safe-automation coverage (x) against false-resolution risk (y), one mark per configuration. One series,
// so no legend; the axes name their metric ids; each point has a hover title and the table below is the text view.
import type { MetricsReport } from "@/lib/types";
import { unit } from "@/lib/validation";

type F = NonNullable<MetricsReport["frontier"]>;
const W = 420, H = 260, L = 48, B = 36, T = 12, R = 16;
const x = (v: number) => L + v * (W - L - R);
const y = (v: number) => H - B - v * (H - B - T);

export function Frontier({ f }: { f: F }) {
  const pts = f.points.map((p) => ({ p, cx: unit(p.coverage), cy: unit(p.risk) })).filter((q) => q.cx !== null && q.cy !== null);
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  return (
    <figure className="frontier">
      <svg role="img" aria-label={`Frontier: ${f.coverage_metric} coverage against ${f.risk_metric} risk`} viewBox={`0 0 ${W} ${H}`} width={W} height={H}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={x(0)} x2={x(1)} y1={y(t)} y2={y(t)} className="grid" />
            <text x={L - 6} y={y(t) + 4} textAnchor="end" className="tick">{t}</text>
            <text x={x(t)} y={H - B + 16} textAnchor="middle" className="tick">{t}</text>
          </g>
        ))}
        <line x1={x(0)} x2={x(1)} y1={y(0)} y2={y(0)} className="axis" />
        <line x1={x(0)} x2={x(0)} y1={y(0)} y2={y(1)} className="axis" />
        <text x={(x(0) + x(1)) / 2} y={H - 4} textAnchor="middle" className="axis-title">{f.coverage_metric} safe-automation coverage →</text>
        <text x={12} y={(y(0) + y(1)) / 2} textAnchor="middle" className="axis-title" transform={`rotate(-90 12 ${(y(0) + y(1)) / 2})`}>{f.risk_metric} risk →</text>
        {pts.map(({ p, cx, cy }) => (
          <g key={p.config_label} data-point>
            <circle cx={x(cx!)} cy={y(cy!)} r={12} className="hit"><title>{`${p.config_label}: coverage ${p.coverage}, risk ${p.risk}`}</title></circle>
            <circle cx={x(cx!)} cy={y(cy!)} r={5} className="dot" />
            <text x={x(cx!) + 9} y={y(cy!) - 8} className="pt-label">{p.config_label}</text>
          </g>
        ))}
      </svg>
      <table className="gb">
        <caption className="muted" style={{ textAlign: "left", captionSide: "top" }}>Frontier points</caption>
        <thead><tr><th>Configuration</th><th>Arm</th><th className="num">{f.coverage_metric} coverage</th><th className="num">{f.risk_metric} risk</th></tr></thead>
        <tbody>
          {f.points.map((p) => (
            <tr key={p.config_label}><td>{p.config_label}</td><td className="mono">{p.arm_id ?? "—"}</td><td className="num">{p.coverage}</td><td className="num">{p.risk}</td></tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}
