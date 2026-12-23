import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, EvalResult } from "../api";
import { Badge, Card, ErrorBox, Kpi, Loading, useLoad } from "../components/ui";
import { ms, pct, short, usd, when } from "../format";

export default function EvalDetail({ slug }: { slug: string }) {
  const { evalId = "" } = useParams();
  const { data: e, error, loading, reload } = useLoad(() => api.evalRun(evalId), [evalId]);
  const [filter, setFilter] = useState<"all" | "failed" | "regressions">("failed");
  const [open, setOpen] = useState<string | null>(null);

  const categories = useMemo(() => {
    const map = new Map<string, { total: number; passed: number }>();
    for (const r of e?.results ?? []) {
      const c = map.get(r.category || "uncategorised") ?? { total: 0, passed: 0 };
      c.total += 1;
      c.passed += r.passed ? 1 : 0;
      map.set(r.category || "uncategorised", c);
    }
    return [...map.entries()].sort();
  }, [e]);

  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!e) return null;

  const regress = new Set(e.regressions);
  const shown: EvalResult[] = e.results.filter((r) =>
    filter === "all" ? true : filter === "failed" ? !r.passed : regress.has(r.case_id),
  );

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <Link to={`/p/${slug}/evals`} className="crumb">Evals</Link>
          <h1>{e.suite} <Badge tone={e.gate_passed ? "good" : "bad"}>gate {e.gate_passed ? "passed" : "failed"}</Badge></h1>
          <p className="muted">
            {when(e.created_at)} · {e.trigger} · {e.branch || "no branch"} {e.git_sha && <code>{e.git_sha.slice(0, 7)}</code>}
          </p>
        </div>
      </header>

      {e.gate_reasons.length > 0 && (
        <div className="alerts">{e.gate_reasons.map((r) => <div key={r} className="alert">{r}</div>)}</div>
      )}

      <div className="kpis">
        <Kpi label="Pass rate" value={pct(e.pass_rate)} sub={`${e.passed} of ${e.total} cases`} tone={e.gate_passed ? "good" : "bad"} />
        <Kpi label="Avg score" value={e.avg_score.toFixed(2)} />
        <Kpi label="Regressions" value={e.regressions.length} sub={`${e.fixed.length} fixed since baseline`} tone={e.regressions.length ? "bad" : undefined} />
        <Kpi label="Avg latency" value={ms(e.avg_latency_ms)} />
        <Kpi label="Agent cost" value={usd(e.total_cost_usd)} sub="whole suite, list price" />
      </div>

      <Card title="By category">
        <div className="cats">
          {categories.map(([name, c]) => (
            <div key={name} className="cat">
              <div className="cat-head"><span>{name}</span><span>{c.passed}/{c.total}</span></div>
              <div className="meter"><div style={{ width: `${(c.passed / c.total) * 100}%` }} /></div>
            </div>
          ))}
        </div>
      </Card>

      <Card
        title="Cases"
        actions={
          <div className="tabs">
            {(["failed", "regressions", "all"] as const).map((f) => (
              <button key={f} className={filter === f ? "on" : ""} onClick={() => setFilter(f)}>
                {f} ({f === "all" ? e.results.length : f === "failed" ? e.results.filter((r) => !r.passed).length : e.regressions.length})
              </button>
            ))}
          </div>
        }
      >
        {shown.length === 0 ? (
          <p className="muted">Nothing to show here.</p>
        ) : (
          <div className="cases">
            {shown.map((r) => (
              <div key={r.case_id} className={`case ${r.passed ? "" : "failed"}`}>
                <button className="case-head" onClick={() => setOpen(open === r.case_id ? null : r.case_id)}>
                  <Badge tone={r.passed ? "good" : "bad"}>{r.passed ? "pass" : "fail"}</Badge>
                  {regress.has(r.case_id) && <Badge tone="warn">regression</Badge>}
                  <code>{r.case_id}</code>
                  <span className="muted">{short(r.input, 80)}</span>
                  <span className="case-meta">{ms(r.latency_ms)} · score {r.score.toFixed(2)}</span>
                </button>
                {open === r.case_id && (
                  <div className="case-body">
                    <ul className="checks">
                      {r.checks.map((c, i) => (
                        <li key={i} className={c.passed ? "ok" : "bad"}>
                          <strong>{c.passed ? "Pass" : "Fail"}</strong> {c.name}
                          {c.detail && <span className="muted"> · {c.detail}</span>}
                        </li>
                      ))}
                    </ul>
                    <h3>Question</h3>
                    <pre>{r.input}</pre>
                    <h3>Answer</h3>
                    <pre>{r.output || "(empty)"}</pre>
                    {r.run_id && <Link to={`/p/${slug}/runs/${r.run_id}`}>Open the trace of this case</Link>}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
