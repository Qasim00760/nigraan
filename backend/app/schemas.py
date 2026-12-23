from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field

from .timeutil import aware

# Responses always carry UTC offsets, even when the database (SQLite) drops them.
UTC = Annotated[datetime, AfterValidator(aware)]

MAX_TEXT = 20_000


def clip(text: str | None) -> str:
    text = text or ""
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + " …[truncated]"


class SpanIn(BaseModel):
    id: str
    parent_id: str | None = None
    name: str = Field(max_length=200)
    kind: Literal["llm", "tool", "retrieval", "approval", "other"] = "other"
    status: Literal["ok", "error"] = "ok"
    model: str = ""
    input: str = ""
    output: str = ""
    error: str = ""
    started_at: datetime
    ended_at: datetime
    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)
    attributes: dict[str, Any] = {}


class RunIn(BaseModel):
    id: str
    name: str = Field(max_length=200)
    status: Literal["ok", "error"] = "ok"
    input: str = ""
    output: str = ""
    error: str = ""
    started_at: datetime
    ended_at: datetime
    environment: str = "production"
    tags: list[str] = []
    attributes: dict[str, Any] = {}
    spans: list[SpanIn] = Field(default=[], max_length=500)


class RunBatchIn(BaseModel):
    runs: list[RunIn] = Field(min_length=1, max_length=100)


class SpanOut(BaseModel):
    id: str
    parent_id: str | None
    name: str
    kind: str
    status: str
    model: str
    input: str
    output: str
    error: str
    started_at: UTC
    ended_at: UTC
    latency_ms: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    attributes: dict[str, Any]

    model_config = {"from_attributes": True}


class RunSummary(BaseModel):
    id: str
    name: str
    status: str
    input: str
    error: str
    started_at: UTC
    latency_ms: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    environment: str
    tags: list[str]

    model_config = {"from_attributes": True}


class RunDetail(RunSummary):
    output: str
    ended_at: UTC
    attributes: dict[str, Any]
    spans: list[SpanOut]


class ProjectIn(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,78}$")
    name: str = Field(max_length=120)
    description: str = ""


class ProjectOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str
    max_cost_per_run_usd: float
    max_error_rate: float
    max_p95_latency_ms: int
    min_eval_pass_rate: float
    created_at: UTC

    model_config = {"from_attributes": True}


class ProjectCreated(ProjectOut):
    api_key: str


class ProjectBudgetsIn(BaseModel):
    max_cost_per_run_usd: float | None = Field(default=None, gt=0)
    max_error_rate: float | None = Field(default=None, ge=0, le=1)
    max_p95_latency_ms: int | None = Field(default=None, gt=0)
    min_eval_pass_rate: float | None = Field(default=None, ge=0, le=1)


class CheckResult(BaseModel):
    name: str
    passed: bool
    score: float = 1.0
    detail: str = ""


class EvalResultIn(BaseModel):
    case_id: str = Field(max_length=120)
    category: str = ""
    input: str = ""
    output: str = ""
    passed: bool
    score: float = Field(ge=0, le=1)
    checks: list[CheckResult] = []
    latency_ms: int = 0
    cost_usd: float = 0.0
    run_id: str | None = None


class EvalRunIn(BaseModel):
    suite: str = Field(max_length=120)
    git_sha: str = ""
    branch: str = ""
    trigger: Literal["manual", "ci"] = "manual"
    results: list[EvalResultIn] = Field(min_length=1, max_length=1000)


class EvalResultOut(EvalResultIn):
    id: str

    model_config = {"from_attributes": True}


class EvalRunSummary(BaseModel):
    id: str
    suite: str
    git_sha: str
    branch: str
    trigger: str
    total: int
    passed: int
    pass_rate: float
    avg_score: float
    avg_latency_ms: int
    total_cost_usd: float
    baseline_id: str | None
    regressions: list[str]
    fixed: list[str]
    gate_passed: bool
    gate_reasons: list[str]
    created_at: UTC

    model_config = {"from_attributes": True}


class EvalRunDetail(EvalRunSummary):
    results: list[EvalResultOut]


class ApprovalIn(BaseModel):
    action: str = Field(max_length=120)
    risk: Literal["low", "medium", "high"] = "high"
    reason: str = ""
    payload: dict[str, Any] = {}
    run_id: str | None = None
    timeout_seconds: int = Field(default=900, ge=10, le=86_400)


class ApprovalDecision(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str = ""


class ApprovalOut(BaseModel):
    id: str
    run_id: str | None
    action: str
    risk: str
    reason: str
    payload: dict[str, Any]
    status: str
    note: str
    created_at: UTC
    expires_at: UTC
    decided_at: UTC | None

    model_config = {"from_attributes": True}
