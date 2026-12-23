export const API_URL = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, "") || "http://localhost:8000";

const TOKEN_KEY = "nigraan-admin-token";

export function adminToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setAdminToken(token: string) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage can be blocked; the token then lives only for this page */
  }
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = adminToken();
  if (token) headers["X-Admin-Token"] = token;
  let res: Response;
  try {
    res = await fetch(API_URL + path, { ...init, headers: { ...headers, ...(init.headers as Record<string, string>) } });
  } catch {
    throw new ApiError(0, "Cannot reach the Nigraan API. It may be waking up; try again in a few seconds.");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep statusText */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export type Project = { id: string; slug: string; name: string; description: string };

export type Span = {
  id: string;
  parent_id: string | null;
  name: string;
  kind: "llm" | "tool" | "retrieval" | "approval" | "other";
  status: string;
  model: string;
  input: string;
  output: string;
  error: string;
  started_at: string;
  ended_at: string;
  latency_ms: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  attributes: Record<string, unknown>;
};

export type RunSummary = {
  id: string;
  name: string;
  status: string;
  input: string;
  error: string;
  started_at: string;
  latency_ms: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  environment: string;
  tags: string[];
};

export type RunDetail = RunSummary & { output: string; ended_at: string; attributes: Record<string, unknown>; spans: Span[] };

export type Alert = { metric: string; value: number; limit: number; message: string };

export type Stats = {
  project: { slug: string; name: string; description: string };
  window_days: number;
  runs: number;
  errors: number;
  error_rate: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  total_cost_usd: number;
  cost_per_run_usd: number;
  tokens_in: number;
  tokens_out: number;
  series: { date: string; runs: number; errors: number; cost_usd: number; p95_latency_ms: number }[];
  by_model: { model: string; calls: number; tokens_in: number; tokens_out: number; cost_usd: number; avg_latency_ms: number }[];
  by_tool: { name: string; kind: string; calls: number; errors: number; p95_latency_ms: number }[];
  top_errors: { error: string; count: number }[];
  latest_eval: { id: string; suite: string; pass_rate: number; total: number; gate_passed: boolean; created_at: string } | null;
  budgets: { max_cost_per_run_usd: number; max_error_rate: number; max_p95_latency_ms: number; min_eval_pass_rate: number };
  alerts: Alert[];
};

export type Check = { name: string; passed: boolean; score: number; detail: string };

export type EvalRunSummary = {
  id: string;
  suite: string;
  git_sha: string;
  branch: string;
  trigger: string;
  total: number;
  passed: number;
  pass_rate: number;
  avg_score: number;
  avg_latency_ms: number;
  total_cost_usd: number;
  baseline_id: string | null;
  regressions: string[];
  fixed: string[];
  gate_passed: boolean;
  gate_reasons: string[];
  created_at: string;
};

export type EvalResult = {
  id: string;
  case_id: string;
  category: string;
  input: string;
  output: string;
  passed: boolean;
  score: number;
  checks: Check[];
  latency_ms: number;
  cost_usd: number;
  run_id: string | null;
};

export type EvalRunDetail = EvalRunSummary & { results: EvalResult[] };

export type Approval = {
  id: string;
  run_id: string | null;
  action: string;
  risk: "low" | "medium" | "high";
  reason: string;
  payload: Record<string, unknown>;
  status: "pending" | "approved" | "rejected" | "expired";
  note: string;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
};

const q = (params: Record<string, string | number | undefined>) => {
  const s = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => v !== undefined && v !== "" && s.set(k, String(v)));
  const str = s.toString();
  return str ? `?${str}` : "";
};

export const api = {
  projects: () => request<Project[]>("/v1/projects"),
  stats: (slug: string, days: number, environment?: string) =>
    request<Stats>(`/v1/projects/${slug}/stats${q({ days, environment })}`),
  runs: (slug: string, params: { status?: string; environment?: string; limit?: number; offset?: number }) =>
    request<RunSummary[]>(`/v1/projects/${slug}/runs${q(params)}`),
  run: (id: string) => request<RunDetail>(`/v1/runs/${id}`),
  evalRuns: (slug: string) => request<EvalRunSummary[]>(`/v1/projects/${slug}/eval-runs?limit=50`),
  evalRun: (id: string) => request<EvalRunDetail>(`/v1/eval-runs/${id}`),
  approvals: (slug: string) => request<Approval[]>(`/v1/projects/${slug}/approvals?limit=100`),
  decide: (id: string, decision: "approved" | "rejected", note: string) =>
    request<Approval>(`/v1/approvals/${id}/decision`, { method: "POST", body: JSON.stringify({ decision, note }) }),
};
