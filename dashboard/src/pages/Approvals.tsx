import { useState } from "react";
import { Link } from "react-router-dom";
import { adminToken, api, Approval } from "../api";
import { Badge, Card, Empty, ErrorBox, Loading, StatusBadge, useLoad } from "../components/ui";
import { ago, when } from "../format";

function Request({ a, slug, onDone }: { a: Approval; slug: string; onDone: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const canDecide = !!adminToken();

  const decide = async (d: "approved" | "rejected") => {
    setBusy(true);
    setErr("");
    try {
      await api.decide(a.id, d, note);
      onDone();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="approval">
      <div className="approval-head">
        <Badge tone={a.risk === "high" ? "bad" : a.risk === "medium" ? "warn" : "muted"}>{a.risk} risk</Badge>
        <strong>{a.action}</strong>
        <span className="muted">asked {ago(a.created_at)}, expires {when(a.expires_at)}</span>
      </div>
      {a.reason && <p>{a.reason}</p>}
      <pre>{JSON.stringify(a.payload, null, 2)}</pre>
      {a.run_id && <Link to={`/p/${slug}/runs/${a.run_id}`}>Run that asked</Link>}
      {canDecide ? (
        <div className="approval-actions">
          <input placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
          <button className="approve" disabled={busy} onClick={() => decide("approved")}>Approve</button>
          <button className="reject" disabled={busy} onClick={() => decide("rejected")}>Reject</button>
        </div>
      ) : (
        <p className="muted">Add the admin token in <Link to="/settings">Settings</Link> to approve or reject.</p>
      )}
      {err && <p className="err-text">{err}</p>}
    </div>
  );
}

export default function Approvals({ slug, onChange }: { slug: string; onChange: () => void }) {
  const { data, error, loading, reload } = useLoad(() => api.approvals(slug), [slug], 5000);
  const done = () => {
    reload();
    onChange();
  };

  if (loading && !data) return <Loading />;
  if (error) return <ErrorBox message={error} onRetry={reload} />;
  const pending = (data ?? []).filter((a) => a.status === "pending");
  const history = (data ?? []).filter((a) => a.status !== "pending");

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Approvals</h1>
          <p className="muted">Risky actions wait here until a person decides. No decision before the deadline counts as a rejection.</p>
        </div>
      </header>
      <Card title={`Waiting (${pending.length})`}>
        {pending.length === 0 ? <Empty>Nothing is waiting for a decision.</Empty> : pending.map((a) => <Request key={a.id} a={a} slug={slug} onDone={done} />)}
      </Card>
      <Card title="History">
        {history.length === 0 ? (
          <Empty>No decisions yet.</Empty>
        ) : (
          <table>
            <thead><tr><th>Status</th><th>Action</th><th>Risk</th><th>Note</th><th className="r">Asked</th><th className="r">Decided</th></tr></thead>
            <tbody>
              {history.map((a) => (
                <tr key={a.id}>
                  <td><StatusBadge status={a.status} /></td>
                  <td><code>{a.action}</code></td>
                  <td>{a.risk}</td>
                  <td className="muted">{a.note || "-"}</td>
                  <td className="r">{when(a.created_at)}</td>
                  <td className="r">{a.decided_at ? when(a.decided_at) : "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
