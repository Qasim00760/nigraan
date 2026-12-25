import { Link } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api";
import { Badge, Card, Empty, ErrorBox, Loading, useLoad } from "../components/ui";
import { ms, pct, usd, when } from "../format";

export default function Evals({ slug }: { slug: string }) {
  const runs = useLoad(() => api.evalRuns(slug), [slug]);
  const stats = useLoad(() => api.stats(slug, 1), [slug]);
  const target = stats.data?.budgets.min_eval_pass_rate ?? 0.85;

  if (runs.loading) return <Loading />;
  if (runs.error) return <ErrorBox message={runs.error} onRetry={runs.reload} />;
  const data = runs.data ?? [];
  const trend = [...data].reverse().map((r) => ({ label: when(r.created_at), pass: r.pass_rate, sha: r.git_sha.slice(0, 7) }));

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Evals</h1>
          <p className="muted">Each run grades the agent on a fixed set of cases. A run fails the gate when the pass rate is under the target or a case that passed before now fails.</p>
        </div>
      </header>
      {data.length === 0 ? (
        <Card><Empty>No eval runs yet. Run <code>nigraan eval suite.yaml</code> or the GitHub Action.</Empty></Card>
      ) : (
        <>
          <Card title="Pass rate over time">
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={trend}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" fontSize={11} tickLine={false} />
                <YAxis domain={[0, 1]} tickFormatter={(v) => pct(v, 0)} width={44} fontSize={12} />
                <Tooltip formatter={(v) => pct(Number(v))} />
                <ReferenceLine y={target} stroke="#ef4444" strokeDasharray="4 4" label={{ value: `target ${pct(target, 0)}`, fontSize: 11, fill: "#ef4444", position: "insideBottomLeft", dy: 14 }} />
                <Line type="monotone" dataKey="pass" name="Pass rate" stroke="#10b981" strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
          </Card>
          <Card>
            <table className="clickable">
              <thead>
                <tr>
                  <th>Gate</th><th>Suite</th><th>Branch / commit</th><th className="r">Passed</th>
                  <th className="r">Regressions</th><th className="r">Avg latency</th><th className="r">Agent cost</th><th className="r">When</th>
                </tr>
              </thead>
              <tbody>
                {data.map((r) => (
                  <tr key={r.id}>
                    <td><Badge tone={r.gate_passed ? "good" : "bad"}>{r.gate_passed ? "passed" : "failed"}</Badge></td>
                    <td><Link to={r.id}>{r.suite}</Link></td>
                    <td>{r.branch || "-"} {r.git_sha && <code>{r.git_sha.slice(0, 7)}</code>}</td>
                    <td className="r">{r.passed}/{r.total} ({pct(r.pass_rate)})</td>
                    <td className="r">{r.regressions.length}</td>
                    <td className="r">{ms(r.avg_latency_ms)}</td>
                    <td className="r">{usd(r.total_cost_usd)}</td>
                    <td className="r">{when(r.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </>
      )}
    </div>
  );
}
