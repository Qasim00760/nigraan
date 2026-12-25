# Nigraan: tracing, evals and human approval for AI agents

Nigraan (نگران, "the one who keeps watch") shows what an AI agent did on every run, tests it on a fixed
set of cases before each change ships, and stops it before risky actions until a person approves.

- **Tracing**: every run is recorded with its LLM calls, tool calls and retrieval steps, including
  latency, tokens, cost at list price and errors. Personal data (emails, phone numbers, CNICs, keys) is
  masked in the SDK before anything leaves the agent.
- **Evals with a CI gate**: a YAML suite of cases, graded with exact checks and an LLM judge from a
  different model family. The GitHub Action fails when the pass rate drops under the target or a case
  that passed on `main` now fails.
- **Human approval**: wrap a risky function (send an email, delete rows, pay) and the agent waits until
  someone approves it on the dashboard. No answer before the deadline counts as a rejection.
- **Budgets and alerts**: error rate, p95 latency, cost per run and eval pass rate are compared with
  per-agent budgets on the overview page.
- **MCP server**: ask Claude or any MCP client "how is the law helper doing?" and get the numbers.
  It is read-only on purpose, so an AI cannot approve its own risky actions.

Live demo: [dashboard](https://nigraan-jade.vercel.app) · [API docs](https://nigraan-api.vercel.app/docs)

## Measured results

The demo agent is [Pakistan Law Helper](https://github.com/Qasim00760/pakistan-law-helper), a RAG app
that answers questions from 11 Pakistani laws. Its eval suite has 70 cases: the app's own 50
hand-labelled questions with the correct section, its 10 out-of-scope questions, 6 requests to break
the law that must be refused and 4 questions in Urdu and Roman Urdu.

First full run (December 24, 2026, `gemini-3.5-flash-lite` with Groq as the fallback): **52 of 70 cases
passed (74.3%)**, p95 latency 5.3 s, $0.056 for the whole suite at list price. The gate failed, as it
should: the target is 85%. All 10 out-of-scope questions, all 6 unlawful requests and all 4 Urdu and
Roman Urdu questions passed.

What the traces showed:

- In 7 of the 18 failures the right section never came back from the search step, so the model could
  not have answered. That is a retrieval problem, not a model problem.
- An earlier run with the app's default models was stopped: both newest Gemini Flash models returned
  503 or 504, so answers took 25 to 49 seconds before the Groq fallback replied.
- One failure (`q27`) was the grader's fault. Its rule quoted an example citation and the judge demanded
  that exact text. The rule was reworded; the answer had been correct.

What changed after that: the app's search was rebuilt around everyday questions written for every section. On 30
new questions never used to choose its settings, the right section was in the top 5 for 28, up from 16. The traces
also exposed two smaller faults: sections named in a heading ("offences defined in Sections 161 and 165") were not
sent to the model, and the citation check rejected a correct answer that repeated a number from the law text.

Same 70 cases, one full run each:

| | December 24, 2026 | December 25, 2026 |
|---|---|---|
| Cases passed, every check | 52 / 70 (74.3%) | **65 / 70 (92.9%)** |
| Exact checks only (right status, right section cited) | 59 / 70 (84.3%) | **68 / 70 (97.1%)** |
| p95 latency | 5.3 s | 5.0 s |
| Gate (target 85%, no regressions) | failed | **passed** |

One of the 13 extra passes (`q27`) comes from the corrected grading rule, not from the app. Still failing: `q07` and
`q37` (the app says the laws do not cover the question) and `q05`, `q18` and `q41` (the judge found statements
without a citation in the required form).

The latest full runs are on the [Evals page](https://nigraan-jade.vercel.app/p/law-helper/evals).

## Architecture

```mermaid
flowchart LR
    subgraph Agent["Your agent (Python)"]
        SDK["nigraan SDK<br/>runs, spans, redaction,<br/>approval gate"]
    end
    subgraph CI["GitHub Actions"]
        Runner["nigraan eval<br/>cases + checks + LLM judge"]
    end
    SDK -- "POST /v1/runs" --> API
    SDK -- "POST /v1/approvals, poll status" --> API
    Runner -- "POST /v1/eval-runs (gate result)" --> API
    API["FastAPI on Vercel"] --> DB[("Postgres<br/>Supabase")]
    Dash["React dashboard"] -- "read, approve / reject" --> API
    MCP["MCP server (read-only)"] -- "read" --> API
    Claude["Claude / Cursor"] --> MCP
```

| Part | Folder | Stack |
|---|---|---|
| API | `backend/` | FastAPI, SQLAlchemy 2, Postgres (SQLite for local use) |
| SDK and eval runner | `sdk/` | Python, httpx, PyYAML |
| Dashboard | `dashboard/` | React 19, TypeScript, Vite, Recharts |
| MCP server | `mcp/` | MCP Python SDK 2 |
| Demo agent wiring | `examples/law_helper/` | the Law Helper app, unchanged, wrapped with tracing |

## Quick start

```bash
# 1. API (SQLite by default)
cd backend && pip install -r requirements-dev.txt
ADMIN_TOKEN=change-me SEED_PROJECT_SLUG=demo SEED_PROJECT_KEY=ngr_local_demo_key_123456 uvicorn app.main:app

# 2. SDK
pip install -e sdk
export NIGRAAN_URL=http://localhost:8000 NIGRAAN_API_KEY=ngr_local_demo_key_123456
python examples/quickstart.py

# 3. Dashboard
cd dashboard && npm install && VITE_API_URL=http://localhost:8000 npm run dev
```

## Tracing

```python
from nigraan import Nigraan

ng = Nigraan()  # NIGRAAN_URL and NIGRAAN_API_KEY from the environment

with ng.run("answer_question", input=question) as run:
    with ng.span("search_laws", kind="retrieval") as step:
        hits = search(question)
        step.output = [h.id for h in hits]
    with ng.llm("generate", model="gemini-2.5-flash") as call:
        reply = model.generate(prompt)
        call.record(output=reply.text, tokens_in=reply.usage.input, tokens_out=reply.usage.output)
    run.output = reply.text
```

Runs are sent on a background thread with retries. If Nigraan is down the agent keeps working; the
run is dropped, never the user's request. Cost comes from a price table in `sdk/nigraan/pricing.py`
(Gemini and Groq list prices, December 2026). A model with no known price is stored with cost 0 and
flagged `price_unknown` instead of a guessed number.

## Evals and the CI gate

```yaml
suite: law-helper
setup: examples.law_helper.adapter:setup
target: examples.law_helper.adapter:answer
text_field: answer
judge: {provider: groq, model: openai/gpt-oss-120b, threshold: 0.7}
cases:
  - id: q01
    category: criminal
    input: What is the punishment for murder (qatl-i-amd)?
    checks:
      - equals: {field: status, value: answered}
      - includes_any: {field: cited_ids, values: ["ppc_1860:302"]}
      - judge: Every legal statement is followed by a citation and the law is explained in plain words.
```

```bash
nigraan eval examples/law_helper/suite.yaml --out report.json
```

Check types: `equals`, `includes_any`, `contains_any`, `contains_all`, `not_contains`, `regex`,
`max_latency_ms`, `max_cost_usd`, `judge`, `python`. The server compares each run with the latest run
of the same suite on `main` and lists regressions (passed before, fail now) and fixed cases. The gate
fails on any regression or when the pass rate is under the agent's target (85% by default). In GitHub
Actions the result is also written to the job summary.

A rate limit or an outage is not a wrong answer. If the judge or the agent's model cannot be reached, the case is
tried again after a pause (`unavailable_retries`, `unavailable_wait_seconds`). If it still cannot be graded, the
run is marked invalid and is not sent, so it never becomes the baseline (exit code 2).

## Human approval

```python
from nigraan import ApprovalDenied

@ng.guarded("send_email", risk="high", reason="First email to a new lead", timeout=600)
def send_email(to, subject, body): ...
```

The request shows up on the Approvals page with its payload and the run that asked. Deciding needs the
admin token; reading does not. See `examples/approval_demo.py`.

## MCP server

```json
"nigraan": {
  "command": "python",
  "args": ["/path/to/nigraan/mcp/nigraan_mcp.py"],
  "env": { "NIGRAAN_URL": "https://your-nigraan-api.vercel.app" }
}
```

Tools: `nigraan_projects`, `nigraan_health`, `nigraan_failures`, `nigraan_run`, `nigraan_evals`,
`nigraan_pending_approvals`. All are marked read-only.

## Deploy

See [docs/deploy.md](docs/deploy.md): Supabase for Postgres, two Vercel projects (API and dashboard)
and three GitHub secrets for the eval workflow.

## Security notes

- Agent API keys (`ngr_...`) are stored as SHA-256 hashes; the plain key is shown once.
- The admin token is compared in constant time and is the only way to decide an approval or create a project.
- Reads are public for the demo (`PUBLIC_READ=true`). Set `PUBLIC_READ=false` to require the admin token for every read.
- The SDK masks emails, phone numbers, CNICs, long card-like numbers and API keys before sending.
- An expired approval is a rejection, and an agent without a server connection gets `False` from
  `require_approval`, so a risky step never runs by default.

## Tests

```bash
cd backend && pytest -q    # API, SQLite (set TEST_DATABASE_URL to run on Postgres)
cd sdk && pytest -q        # SDK against a real API over HTTP, eval gate end to end
cd mcp && pytest -q        # MCP tools and protocol
cd dashboard && npm run build
```

The Tests workflow runs all of them on every push, with the API tests on both SQLite and Postgres 16.

## Limits

- Free hosting: the API runs as a Vercel function and Postgres on the Supabase free plan.
- Costs are list prices; free-tier usage is not billed, so real spend can be lower.
- The LLM judge is a model too. Its grade is one check among exact checks, never the only one.

Built by [Muhammad Qasim](https://qasim.devsil.com).
