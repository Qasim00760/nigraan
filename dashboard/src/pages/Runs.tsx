import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { Card, Empty, ErrorBox, Loading, StatusBadge, useLoad } from "../components/ui";
import { ago, ms, num, short, usd } from "../format";

const PAGE = 50;

export default function Runs({ slug }: { slug: string }) {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const environment = params.get("environment") ?? "";
  const page = Number(params.get("page") ?? 0);
  const { data, error, loading, reload } = useLoad(
    () => api.runs(slug, { status: status || undefined, environment: environment || undefined, limit: PAGE, offset: page * PAGE }),
    [slug, status, environment, page],
    20000,
  );

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key !== "page") next.delete("page");
    setParams(next);
  };

  return (
    <div className="page">
      <header className="page-head">
        <h1>Runs</h1>
        <div className="filters">
          <select value={status} onChange={(e) => set("status", e.target.value)} aria-label="Status">
            <option value="">All statuses</option>
            <option value="ok">ok</option>
            <option value="error">error</option>
          </select>
          <select value={environment} onChange={(e) => set("environment", e.target.value)} aria-label="Environment">
            <option value="">All environments</option>
            <option value="production">production</option>
            <option value="eval">eval</option>
          </select>
        </div>
      </header>
      <Card>
        {loading && !data ? (
          <Loading />
        ) : error ? (
          <ErrorBox message={error} onRetry={reload} />
        ) : !data?.length ? (
          <Empty>No runs match these filters.</Empty>
        ) : (
          <table className="clickable">
            <thead>
              <tr>
                <th>Status</th><th>Run</th><th>Input</th><th>Env</th>
                <th className="r">Latency</th><th className="r">Tokens</th><th className="r">Cost</th><th className="r">When</th>
              </tr>
            </thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.id}>
                  <td><StatusBadge status={r.status} /></td>
                  <td><Link to={r.id}>{r.name}</Link></td>
                  <td className="muted">{short(r.error ? r.error.split("\n")[0] : r.input, 70)}</td>
                  <td>{r.environment}</td>
                  <td className="r">{ms(r.latency_ms)}</td>
                  <td className="r">{num(r.tokens_in + r.tokens_out)}</td>
                  <td className="r">{usd(r.cost_usd)}</td>
                  <td className="r" title={r.started_at}>{ago(r.started_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <div className="pager">
          <button disabled={page === 0} onClick={() => set("page", String(page - 1))}>Newer</button>
          <span>Page {page + 1}</span>
          <button disabled={(data?.length ?? 0) < PAGE} onClick={() => set("page", String(page + 1))}>Older</button>
        </div>
      </Card>
    </div>
  );
}
