import { NavLink, Navigate, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { api } from "./api";
import { ErrorBox, Loading, useLoad } from "./components/ui";
import Approvals from "./pages/Approvals";
import EvalDetail from "./pages/EvalDetail";
import Evals from "./pages/Evals";
import Overview from "./pages/Overview";
import RunDetail from "./pages/RunDetail";
import Runs from "./pages/Runs";
import Settings from "./pages/Settings";

function Logo() {
  return (
    <div className="logo">
      <svg viewBox="0 0 32 32" width="28" height="28" aria-hidden="true">
        <rect width="32" height="32" rx="7" fill="#1e293b" />
        <path d="M5 16c3-5.5 6.7-8 11-8s8 2.5 11 8c-3 5.5-6.7 8-11 8s-8-2.5-11-8z" fill="none" stroke="#34d399" strokeWidth="2.4" />
        <circle cx="16" cy="16" r="3.6" fill="#34d399" />
      </svg>
      <div>
        <div className="logo-name">Nigraan</div>
        <div className="logo-sub">AI agent monitoring</div>
      </div>
    </div>
  );
}

function Shell() {
  const { slug = "" } = useParams();
  const navigate = useNavigate();
  const projects = useLoad(() => api.projects(), []);
  const approvals = useLoad(() => api.approvals(slug), [slug], 15000);
  const pending = approvals.data?.filter((a) => a.status === "pending").length ?? 0;

  return (
    <div className="layout">
      <aside className="sidebar">
        <Logo />
        <label className="field">
          <span>Agent</span>
          <select value={slug} onChange={(e) => navigate(`/p/${e.target.value}`)}>
            {(projects.data ?? []).map((p) => (
              <option key={p.slug} value={p.slug}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <nav>
          <NavLink end to={`/p/${slug}`}>Overview</NavLink>
          <NavLink to={`/p/${slug}/runs`}>Runs</NavLink>
          <NavLink to={`/p/${slug}/evals`}>Evals</NavLink>
          <NavLink to={`/p/${slug}/approvals`}>
            Approvals {pending > 0 && <span className="count">{pending}</span>}
          </NavLink>
          <NavLink to="/settings">Settings</NavLink>
        </nav>
        <div className="sidebar-foot">
          <a href="https://github.com/Qasim00760/nigraan" target="_blank" rel="noreferrer">Source on GitHub</a>
          <span>Built by Muhammad Qasim</span>
        </div>
      </aside>
      <main className="content">
        <Routes>
          <Route index element={<Overview slug={slug} />} />
          <Route path="runs" element={<Runs slug={slug} />} />
          <Route path="runs/:runId" element={<RunDetail slug={slug} />} />
          <Route path="evals" element={<Evals slug={slug} />} />
          <Route path="evals/:evalId" element={<EvalDetail slug={slug} />} />
          <Route path="approvals" element={<Approvals slug={slug} onChange={approvals.reload} />} />
        </Routes>
      </main>
    </div>
  );
}

function Home() {
  const { data, error, loading, reload } = useLoad(() => api.projects(), []);
  if (loading) return <div className="center"><Loading /></div>;
  if (error) return <div className="center"><ErrorBox message={error} onRetry={reload} /></div>;
  if (!data?.length) return <div className="center"><p>No agents are being monitored yet.</p></div>;
  return <Navigate to={`/p/${data[0].slug}`} replace />;
}

function SettingsPage() {
  const projects = useLoad(() => api.projects(), []);
  const first = projects.data?.[0]?.slug ?? "";
  return (
    <div className="layout">
      <aside className="sidebar">
        <Logo />
        <nav>
          {first && <NavLink to={`/p/${first}`}>Back to dashboard</NavLink>}
        </nav>
      </aside>
      <main className="content">
        <Settings />
      </main>
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="/p/:slug/*" element={<Shell />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
