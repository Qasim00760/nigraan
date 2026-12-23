import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, Span } from "../api";
import { Badge, Card, ErrorBox, Kpi, Loading, StatusBadge, useLoad } from "../components/ui";
import { ms, num, pretty, usd, when } from "../format";

const KIND_COLOR: Record<string, string> = {
  llm: "#6366f1",
  tool: "#0ea5e9",
  retrieval: "#10b981",
  approval: "#f59e0b",
  other: "#94a3b8",
};

type Row = Span & { depth: number; offset: number };

function layout(spans: Span[], runStart: number): Row[] {
  const byParent = new Map<string | null, Span[]>();
  const ids = new Set(spans.map((s) => s.id));
  for (const s of spans) {
    const parent = s.parent_id && ids.has(s.parent_id) ? s.parent_id : null;
    byParent.set(parent, [...(byParent.get(parent) ?? []), s]);
  }
  const rows: Row[] = [];
  const walk = (parent: string | null, depth: number) => {
    const kids = (byParent.get(parent) ?? []).sort((a, b) => a.started_at.localeCompare(b.started_at));
    for (const k of kids) {
      rows.push({ ...k, depth, offset: new Date(k.started_at).getTime() - runStart });
      walk(k.id, depth + 1);
    }
  };
  walk(null, 0);
  return rows;
}

export default function RunDetail({ slug }: { slug: string }) {
  const { runId = "" } = useParams();
  const { data: run, error, loading, reload } = useLoad(() => api.run(runId), [runId]);
  const [selected, setSelected] = useState<string | null>(null);

  const rows = useMemo(
    () => (run ? layout(run.spans, new Date(run.started_at).getTime()) : []),
    [run],
  );

  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!run) return null;

  const total = Math.max(run.latency_ms, ...rows.map((r) => r.offset + r.latency_ms), 1);
  const span = rows.find((r) => r.id === selected) ?? null;
  const caseId = run.attributes?.case_id as string | undefined;

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <Link to={`/p/${slug}/runs`} className="crumb">Runs</Link>
          <h1>{run.name} <StatusBadge status={run.status} /></h1>
          <p className="muted">{when(run.started_at)} · {run.environment}{caseId ? ` · eval case ${caseId}` : ""} · <code>{run.id}</code></p>
        </div>
      </header>

      <div className="kpis">
        <Kpi label="Latency" value={ms(run.latency_ms)} />
        <Kpi label="Steps" value={run.spans.length} />
        <Kpi label="Tokens" value={num(run.tokens_in + run.tokens_out)} sub={`${num(run.tokens_in)} in / ${num(run.tokens_out)} out`} />
        <Kpi label="Cost" value={usd(run.cost_usd)} sub="at list price" />
      </div>

      {run.error && (
        <Card title="Error">
          <pre className="error-pre">{run.error}</pre>
        </Card>
      )}

      <Card title="Trace" actions={<span className="legend">{Object.entries(KIND_COLOR).map(([k, c]) => <span key={k}><i style={{ background: c }} />{k}</span>)}</span>}>
        {rows.length === 0 ? (
          <p className="muted">This run has no recorded steps.</p>
        ) : (
          <div className="waterfall">
            {rows.map((r) => (
              <button
                key={r.id}
                className={`wf-row ${selected === r.id ? "active" : ""}`}
                onClick={() => setSelected(selected === r.id ? null : r.id)}
              >
                <span className="wf-name" style={{ paddingLeft: 8 + r.depth * 16 }}>
                  {r.status === "error" && <span className="dot-bad" />}
                  {r.name}
                </span>
                <span className="wf-track">
                  <span
                    className="wf-bar"
                    style={{
                      left: `${(r.offset / total) * 100}%`,
                      width: `${Math.max((r.latency_ms / total) * 100, 0.6)}%`,
                      background: r.status === "error" ? "#ef4444" : KIND_COLOR[r.kind],
                    }}
                  />
                </span>
                <span className="wf-time">{ms(r.latency_ms)}</span>
              </button>
            ))}
          </div>
        )}
      </Card>

      {span && (
        <Card
          title={<>{span.name} <Badge tone="info">{span.kind}</Badge> <StatusBadge status={span.status} /></>}
          actions={<button onClick={() => setSelected(null)}>Close</button>}
        >
          <div className="span-meta">
            <span>Started +{ms(span.offset)}</span>
            <span>Took {ms(span.latency_ms)}</span>
            {span.model && <span>Model <code>{span.model}</code></span>}
            {span.kind === "llm" && <span>Tokens {num(span.tokens_in)} in / {num(span.tokens_out)} out</span>}
            {span.kind === "llm" && <span>Cost {usd(span.cost_usd)}{span.attributes?.price_unknown ? " (price unknown)" : ""}</span>}
          </div>
          {span.error && <pre className="error-pre">{span.error}</pre>}
          <div className="grid-2">
            <div>
              <h3>Input</h3>
              <pre>{pretty(span.input) || "(empty)"}</pre>
            </div>
            <div>
              <h3>Output</h3>
              <pre>{pretty(span.output) || "(empty)"}</pre>
            </div>
          </div>
          {Object.keys(span.attributes).length > 0 && (
            <>
              <h3>Attributes</h3>
              <pre>{JSON.stringify(span.attributes, null, 2)}</pre>
            </>
          )}
        </Card>
      )}

      <div className="grid-2">
        <Card title="Input"><pre>{pretty(run.input) || "(empty)"}</pre></Card>
        <Card title="Output"><pre>{pretty(run.output) || "(empty)"}</pre></Card>
      </div>
    </div>
  );
}
