import { useState } from "react";
import { Link } from "react-router-dom";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api";
import { Badge, Card, Empty, ErrorBox, Kpi, Loading, useLoad } from "../components/ui";
import { ms, num, pct, usd } from "../format";

const ENVS = ["", "production", "eval"];

export default function Overview({ slug }: { slug: string }) {
  const [days, setDays] = useState(7);
  const [env, setEnv] = useState("");
  const { data: s, error, loading, reload } = useLoad(() => api.stats(slug, days, env || undefined), [slug, days, env], 30000);

  if (loading && !s) return <Loading />;
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  if (!s) return null;

  // days without runs have no latency, so the line skips them instead of dropping to zero
  const series = s.series.map((d) => ({ ...d, label: d.date.slice(5), p95: d.runs ? d.p95_latency_ms : null }));
  const b = s.budgets;

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>{s.project.name}</h1>
          {s.project.description && <p className="muted">{s.project.description}</p>}
        </div>
        <div className="filters">
          <select value={env} onChange={(e) => setEnv(e.target.value)} aria-label="Environment">
            {ENVS.map((e) => (
              <option key={e} value={e}>{e ? e : "All environments"}</option>
            ))}
          </select>
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Time window">
            {[1, 7, 30, 90].map((d) => (
              <option key={d} value={d}>Last {d} day{d > 1 ? "s" : ""}</option>
            ))}
          </select>
        </div>
      </header>

      {s.alerts.length > 0 ? (
        <div className="alerts">
          {s.alerts.map((a) => (
            <div key={a.metric} className="alert">{a.message}</div>
          ))}
        </div>
      ) : (
        s.runs > 0 && <div className="all-good">All metrics are within budget.</div>
      )}

      <div className="kpis">
        <Kpi label="Runs" value={num(s.runs)} sub={`${num(s.errors)} failed`} />
        <Kpi label="Error rate" value={pct(s.error_rate)} sub={`budget ${pct(b.max_error_rate, 0)}`}
             tone={s.runs ? (s.error_rate > b.max_error_rate ? "bad" : "good") : undefined} />
        <Kpi label="p95 latency" value={ms(s.p95_latency_ms)} sub={`p50 ${ms(s.p50_latency_ms)}`}
             tone={s.runs ? (s.p95_latency_ms > b.max_p95_latency_ms ? "bad" : "good") : undefined} />
        <Kpi label="Cost per run" value={usd(s.cost_per_run_usd)} sub={`${usd(s.total_cost_usd)} total at list price`}
             tone={s.runs ? (s.cost_per_run_usd > b.max_cost_per_run_usd ? "bad" : "good") : undefined} />
        <Kpi
          label="Latest eval"
          value={s.latest_eval ? pct(s.latest_eval.pass_rate) : "none"}
          sub={s.latest_eval ? <Link to={`evals/${s.latest_eval.id}`}>{s.latest_eval.total} cases, gate {s.latest_eval.gate_passed ? "passed" : "failed"}</Link> : "no eval run yet"}
          tone={s.latest_eval ? (s.latest_eval.gate_passed ? "good" : "bad") : undefined}
        />
      </div>

      {s.runs === 0 ? (
        <Card><Empty>No runs in this window. Send traces with the Python SDK or run an eval suite.</Empty></Card>
      ) : (
        <>
          <div className="grid-2">
            <Card title="Runs and errors per day">
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={series}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="label" tickLine={false} fontSize={12} />
                  <YAxis allowDecimals={false} width={36} fontSize={12} />
                  <Tooltip />
                  <Bar dataKey="runs" name="Runs" fill="#10b981" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="errors" name="Errors" fill="#ef4444" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </Card>
            <Card title="p95 latency per day">
              <ResponsiveContainer width="100%" height={220}>
                <LineChart data={series}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="label" tickLine={false} fontSize={12} />
                  <YAxis width={48} fontSize={12} tickFormatter={(v) => ms(v)} />
                  <Tooltip formatter={(v) => ms(Number(v))} />
                  <Line type="linear" dataKey="p95" name="p95" stroke="#6366f1" strokeWidth={2} dot={{ r: 3 }} connectNulls />
                </LineChart>
              </ResponsiveContainer>
            </Card>
          </div>

          <div className="grid-2">
            <Card title="Cost per day (list price)">
              <ResponsiveContainer width="100%" height={200}>
                <AreaChart data={series}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="label" tickLine={false} fontSize={12} />
                  <YAxis width={60} fontSize={12} tickFormatter={(v) => usd(v)} />
                  <Tooltip formatter={(v) => usd(Number(v))} />
                  <Area type="linear" dataKey="cost_usd" name="Cost" stroke="#f59e0b" fill="#fef3c7" />
                </AreaChart>
              </ResponsiveContainer>
            </Card>
            <Card title="Top errors">
              {s.top_errors.length === 0 ? (
                <Empty>No errors in this window.</Empty>
              ) : (
                <ul className="error-list">
                  {s.top_errors.map((e) => (
                    <li key={e.error}>
                      <Badge tone="bad">{e.count}x</Badge> <code>{e.error}</code>
                    </li>
                  ))}
                </ul>
              )}
              <Link className="more" to="runs?status=error">See failed runs</Link>
            </Card>
          </div>

          <div className="grid-2">
            <Card title="Models">
              <table>
                <thead>
                  <tr><th>Model</th><th className="r">Calls</th><th className="r">Tokens in / out</th><th className="r">Avg latency</th><th className="r">Cost</th></tr>
                </thead>
                <tbody>
                  {s.by_model.map((m) => (
                    <tr key={m.model}>
                      <td><code>{m.model}</code></td>
                      <td className="r">{num(m.calls)}</td>
                      <td className="r">{num(m.tokens_in)} / {num(m.tokens_out)}</td>
                      <td className="r">{ms(m.avg_latency_ms)}</td>
                      <td className="r">{usd(m.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
            <Card title="Tools and retrieval">
              <table>
                <thead>
                  <tr><th>Step</th><th>Kind</th><th className="r">Calls</th><th className="r">Errors</th><th className="r">p95</th></tr>
                </thead>
                <tbody>
                  {s.by_tool.map((t) => (
                    <tr key={t.name}>
                      <td><code>{t.name}</code></td>
                      <td>{t.kind}</td>
                      <td className="r">{num(t.calls)}</td>
                      <td className="r">{t.errors}</td>
                      <td className="r">{ms(t.p95_latency_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
