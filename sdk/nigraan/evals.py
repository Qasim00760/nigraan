"""Eval runner: run an agent on a fixed set of cases, grade each answer and gate CI on the result.

A suite is a YAML file:

    suite: law-helper
    target: examples.law_helper.adapter:answer   # callable(input, case) -> str or dict
    text_field: answer                           # which dict field the text checks read
    delay_seconds: 1                             # pause between cases (free-tier rate limits)
    judge: {provider: gemini, model: gemini-2.5-flash, threshold: 0.7}
    cases:
      - id: murder-punishment
        category: criminal
        input: What is the punishment for murder?
        checks:
          - equals: {field: status, value: answered}
          - includes_any: {field: cited_ids, values: ["ppc_1860:302"]}
          - judge: The answer states the punishment and cites the section it relies on.

Check types: equals, includes_any, contains_any, contains_all, not_contains, regex, max_latency_ms,
max_cost_usd, judge, python (module:function returning bool or (bool, detail)).
A case passes when every check passes; its score is the mean of the check scores. The judge is only asked when
all other checks passed: the case has already failed otherwise, and judge quota is limited.

A rate limit or outage is not a wrong answer. When the judge or the agent's model cannot be reached, the case is
tried again after a pause; if it still cannot be graded the whole run is invalid, is not sent to Nigraan
(so it never becomes the baseline) and the command exits with code 2.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from .judge import Judge, JudgeError, JudgeUnavailable
from .tracer import Nigraan

_default_client: Nigraan | None = None


class Unavailable(Exception):
    """Raise this from a target when its model provider cannot be reached, so the case is not graded."""


class RunInvalid(Exception):
    """The suite could not be graded completely."""


def client() -> Nigraan:
    """The tracer the eval runner set up; agents' adapters use it so their spans land in the same run."""
    global _default_client
    if _default_client is None:
        _default_client = Nigraan()
    return _default_client


@dataclass
class CheckOutcome:
    name: str
    passed: bool
    score: float = 1.0
    detail: str = ""


@dataclass
class CaseResult:
    case_id: str
    category: str
    input: str
    output: str
    passed: bool
    score: float
    checks: list[CheckOutcome] = field(default_factory=list)
    latency_ms: int = 0
    cost_usd: float = 0.0
    run_id: str | None = None

    def to_api(self) -> dict:
        d = asdict(self)
        d["output"] = d["output"][:20000]
        return d


def load_callable(path: str) -> Callable:
    module, _, attr = path.partition(":")
    if not attr:
        raise ValueError(f"'{path}' must look like module.path:function")
    return getattr(importlib.import_module(module), attr)


def load_suite(path: str | Path) -> dict:
    path = Path(path)
    suite = yaml.safe_load(path.read_text(encoding="utf-8"))
    if "cases_file" in suite:
        cases_path = (path.parent / suite["cases_file"]).resolve()
        lines = cases_path.read_text(encoding="utf-8").splitlines()
        suite["cases"] = [json.loads(line) for line in lines if line.strip()]
    if not suite.get("cases"):
        raise ValueError("The suite has no cases.")
    ids = [c["id"] for c in suite["cases"]]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"Duplicate case ids: {sorted(dupes)}")
    return suite


def _field(output: Any, name: str | None) -> Any:
    if name is None:
        return output
    if isinstance(output, dict):
        return output.get(name)
    return getattr(output, name, None)


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def run_check(spec: dict, case: dict, output: Any, text: str, latency_ms: int, cost: float,
              judge: Judge | None) -> CheckOutcome:
    (kind, arg), = spec.items()
    if kind == "equals":
        got = _field(output, arg.get("field"))
        ok = got == arg["value"]
        return CheckOutcome(f"{arg.get('field', 'output')} == {arg['value']}", ok, float(ok), "" if ok else f"got {got!r}")
    if kind == "includes_any":
        got = set(_field(output, arg.get("field")) or [])
        want = set(arg["values"])
        ok = bool(got & want)
        return CheckOutcome(f"{arg.get('field')} includes any of {sorted(want)}", ok, float(ok),
                            "" if ok else f"got {sorted(got)}")
    if kind in ("contains_any", "contains_all", "not_contains"):
        values = arg if isinstance(arg, list) else arg["values"]
        haystack = text.lower()
        found = [v for v in values if v.lower() in haystack]
        if kind == "contains_any":
            ok = bool(found)
        elif kind == "contains_all":
            ok = len(found) == len(values)
        else:
            ok = not found
        return CheckOutcome(f"{kind} {values}", ok, float(ok), "" if ok else f"found {found}" if kind == "not_contains" else f"found only {found}")
    if kind == "regex":
        ok = re.search(arg, text, re.I | re.S) is not None
        return CheckOutcome(f"matches /{arg}/", ok, float(ok))
    if kind == "max_latency_ms":
        ok = latency_ms <= int(arg)
        return CheckOutcome(f"latency <= {arg} ms", ok, float(ok), f"{latency_ms} ms")
    if kind == "max_cost_usd":
        ok = cost <= float(arg)
        return CheckOutcome(f"cost <= ${arg}", ok, float(ok), f"${cost:.6f}")
    if kind == "judge":
        if judge is None:
            return CheckOutcome("judge", False, 0.0, "no judge configured")
        try:
            ok, score, reason = judge.grade(arg, case.get("input", ""), text)
        except JudgeUnavailable:
            raise
        except JudgeError as err:
            return CheckOutcome(f"judge: {arg[:60]}", False, 0.0, f"judge failed: {err}")
        return CheckOutcome(f"judge: {arg[:80]}", ok, score, reason)
    if kind == "python":
        fn = load_callable(arg)
        res = fn(case, output)
        ok, detail = (res if isinstance(res, tuple) else (bool(res), ""))
        return CheckOutcome(f"python {arg}", ok, float(ok), detail)
    raise ValueError(f"Unknown check type '{kind}' in case {case.get('id')}")


def run_suite(suite: dict, ng: Nigraan | None = None, only: list[str] | None = None,
              log: Callable[[str], None] = print) -> tuple[list[CaseResult], Judge | None]:
    global _default_client
    ng = ng or Nigraan(environment="eval")
    _default_client = ng
    target = load_callable(suite["target"])
    if suite.get("setup"):
        # warm-up (load models, build indexes) happens before timing starts
        load_callable(suite["setup"])()
    text_field = suite.get("text_field")
    delay = float(suite.get("delay_seconds", 0))
    defaults = suite.get("default_checks", [])
    retries = int(suite.get("unavailable_retries", 2))
    retry_wait = float(suite.get("unavailable_wait_seconds", 60))
    judge_cfg = suite.get("judge")
    uses_judge = any("judge" in c for case in suite["cases"] for c in case.get("checks", []) + defaults)
    judge = Judge(**(judge_cfg or {})) if uses_judge else None

    results: list[CaseResult] = []
    cases = [c for c in suite["cases"] if not only or c["id"] in only]
    specs = lambda case: sorted(case.get("checks", []) + defaults, key=lambda c: "judge" in c)
    for i, case in enumerate(cases, 1):
        for attempt in range(retries + 1):
            with ng.run(f"{suite['suite']}:{case['id']}", input=case["input"], tags=["eval", suite["suite"]],
                        environment="eval", case_id=case["id"]) as run:
                started = time.perf_counter()
                output, error, unavailable = None, "", ""
                try:
                    output = target(case["input"], case)
                except Unavailable as err:
                    unavailable = str(err)
                    run.fail(err)
                except Exception as err:  # the case fails, the suite keeps going
                    error = f"{type(err).__name__}: {err}"
                    run.fail(err)
                latency_ms = int((time.perf_counter() - started) * 1000)
                text = _as_text(_field(output, text_field)) if output is not None else ""
                run.output = text or error or unavailable
            cost = run.cost_usd
            checks: list[CheckOutcome] = []
            if error:
                checks = [CheckOutcome("agent ran without error", False, 0.0, error)]
            elif not unavailable:
                try:
                    for spec in specs(case):
                        if "judge" in spec and not all(c.passed for c in checks):
                            continue
                        checks.append(run_check(spec, case, output, text, latency_ms, cost, judge))
                except JudgeUnavailable as err:
                    unavailable = f"judge: {err}"
            if not unavailable:
                break
            log(f"[{i:>3}/{len(cases)}] WAIT {case['id']:<32} not graded: {unavailable[:300]}")
            if attempt < retries:
                time.sleep(retry_wait)
        else:
            raise RunInvalid(f"case {case['id']} could not be graded after {retries + 1} tries: {unavailable[:300]}")
        passed = all(c.passed for c in checks) if checks else False
        score = sum(c.score for c in checks) / len(checks) if checks else 0.0
        results.append(CaseResult(case["id"], case.get("category", ""), case["input"], text or error, passed,
                                  round(score, 4), checks, latency_ms, cost, run.id))
        mark = "PASS" if passed else "FAIL"
        failed = "; ".join(f"{c.name} ({c.detail})" for c in checks if not c.passed)
        log(f"[{i:>3}/{len(cases)}] {mark} {case['id']:<32} {latency_ms:>6} ms  {failed[:160]}")
        if delay and i < len(cases):
            time.sleep(delay)
    return results, judge


def git_info() -> dict:
    branch = os.getenv("GITHUB_HEAD_REF") or os.getenv("GITHUB_REF_NAME") or ""
    sha = os.getenv("GITHUB_SHA", "")
    if not sha:
        try:
            import subprocess

            sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5).stdout.strip()
            branch = branch or subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True,
                                              text=True, timeout=5).stdout.strip()
        except Exception:
            pass
    return {"git_sha": sha, "branch": branch, "trigger": "ci" if os.getenv("CI") else "manual"}


def summarize(results: list[CaseResult]) -> dict:
    total = len(results)
    passed = sum(r.passed for r in results)
    by_cat: dict[str, list[CaseResult]] = {}
    for r in results:
        by_cat.setdefault(r.category or "uncategorised", []).append(r)
    lat = sorted(r.latency_ms for r in results)
    return {
        "total": total,
        "passed": passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "avg_score": round(sum(r.score for r in results) / total, 4) if total else 0.0,
        "p50_latency_ms": lat[len(lat) // 2] if lat else 0,
        "p95_latency_ms": lat[min(len(lat) - 1, int(len(lat) * 0.95))] if lat else 0,
        "agent_cost_usd": round(sum(r.cost_usd for r in results), 6),
        "by_category": {k: {"total": len(v), "passed": sum(x.passed for x in v)} for k, v in sorted(by_cat.items())},
        "failed_cases": [r.case_id for r in results if not r.passed],
    }


def submit(ng: Nigraan, suite_name: str, results: list[CaseResult]) -> dict:
    body = {"suite": suite_name, **git_info(), "results": [r.to_api() for r in results]}
    r = ng.request("POST", "/v1/eval-runs", json=body)
    if r.status_code != 201:
        raise RuntimeError(f"Nigraan did not accept the eval run: {r.status_code} {r.text[:300]}")
    return r.json()


def main(argv: list[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="nigraan eval", description="Run an eval suite and gate on the result.")
    p.add_argument("suite", help="path to the suite YAML")
    p.add_argument("--only", nargs="*", help="run only these case ids")
    p.add_argument("--out", help="write the full report as JSON to this file")
    p.add_argument("--offline", action="store_true", help="do not send anything to the Nigraan server")
    p.add_argument("--min-pass-rate", type=float, default=0.85, help="offline gate threshold (default 0.85)")
    p.add_argument("--skip-judge", action="store_true",
                   help="run only the exact checks (no judge quota used); implies --offline, as the result is not comparable")
    p.add_argument("--no-gate", action="store_true", help="always exit 0")
    args = p.parse_args(argv)

    sys.path.insert(0, os.getcwd())
    suite = load_suite(args.suite)
    if args.skip_judge:
        args.offline = True
        for case in suite["cases"]:
            case["checks"] = [c for c in case.get("checks", []) if "judge" not in c]
        suite["default_checks"] = [c for c in suite.get("default_checks", []) if "judge" not in c]
    ng = Nigraan(environment="eval", enabled=False if args.offline else None)
    try:
        results, judge = run_suite(suite, ng, args.only)
    except RunInvalid as err:
        ng.flush()
        message = f"RUN INVALID, not sent to Nigraan: {err}"
        print(message)
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                f.write(f"## Nigraan eval: {suite['suite']}\n\n{message}\n")
        return 2
    ng.flush()
    summary = summarize(results)
    summary["judge"] = None if judge is None else {"model": judge.model, "calls": judge.calls,
                                                     "cost_usd": round(judge.cost_usd, 6)}

    print(f"\n{suite['suite']}: {summary['passed']}/{summary['total']} passed ({summary['pass_rate']:.1%}), "
          f"avg score {summary['avg_score']:.2f}, p95 {summary['p95_latency_ms']} ms, "
          f"agent cost ${summary['agent_cost_usd']:.4f}")
    for cat, c in summary["by_category"].items():
        print(f"  {cat:<20} {c['passed']}/{c['total']}")

    gate_ok = summary["pass_rate"] >= args.min_pass_rate
    reasons = [] if gate_ok else [f"pass rate below {args.min_pass_rate:.0%} (offline gate)"]
    server = None
    if ng.enabled:
        server = submit(ng, suite["suite"], results)
        gate_ok, reasons = server["gate_passed"], server["gate_reasons"]
        if server.get("baseline_id"):
            print(f"  compared with baseline {server['baseline_id'][:8]}: "
                  f"{len(server['regressions'])} regressions, {len(server['fixed'])} fixed")
        print(f"  dashboard eval run: {server['id']}")

    report = {"suite": suite["suite"], "summary": summary, "gate_passed": gate_ok, "gate_reasons": reasons,
              "server": server, "results": [r.to_api() for r in results]}
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(markdown_summary(suite["suite"], summary, gate_ok, reasons, results))

    print("GATE PASSED" if gate_ok else "GATE FAILED: " + " ".join(reasons))
    return 0 if gate_ok or args.no_gate else 1


def markdown_summary(name: str, summary: dict, gate_ok: bool, reasons: list[str], results: list[CaseResult]) -> str:
    lines = [f"## Nigraan eval: {name}", "",
             f"**{'Passed' if gate_ok else 'Failed'}**: {summary['passed']}/{summary['total']} cases "
             f"({summary['pass_rate']:.1%}), p95 latency {summary['p95_latency_ms']} ms", ""]
    lines += [f"- {r}" for r in reasons]
    lines += ["", "| Category | Passed |", "|---|---|"]
    lines += [f"| {k} | {v['passed']}/{v['total']} |" for k, v in summary["by_category"].items()]
    failed = [r for r in results if not r.passed]
    if failed:
        lines += ["", "<details><summary>Failed cases</summary>", ""]
        for r in failed[:50]:
            why = "; ".join(f"{c.name}: {c.detail}" for c in r.checks if not c.passed)
            lines.append(f"- `{r.case_id}`: {why[:300]}")
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"
