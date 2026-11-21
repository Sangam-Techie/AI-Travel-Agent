"""
Pure scoring logic for the eval (no network, no model), so it can be unit-tested.

A case PASSES when all three hold:
  1. every tool in `required` was called at least once,
  2. no tool outside `allowed` was called (this is how "should NOT call a tool" is checked),
  3. for each tool in `expect_args`, at least one call carried all the expected arguments.
"""
import json
import math
from dataclasses import dataclass, field


@dataclass
class CaseResult:
    id: str
    category: str
    prompt: str
    called_tools: list[str] = field(default_factory=list)
    missing_tools: list[str] = field(default_factory=list)
    unexpected_tools: list[str] = field(default_factory=list)
    arg_mismatches: list[str] = field(default_factory=list)
    tool_ok: bool = False
    args_ok: bool = False
    error: str | None = None  # the model call itself failed (timeout, rate limit, ...)
    latency_s: float = 0.0
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def passed(self) -> bool:
        return self.error is None and self.tool_ok and self.args_ok


def extract_tool_calls(traces: list[dict]) -> list[dict]:
    """Tool calls the MODEL asked for, in order, from the agent's own trace log."""
    calls = []
    for t in traces:
        if t.get("event") == "tool_start":
            try:
                args = json.loads(t.get("args") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"name": t["tool"], "args": args})
    return calls


def _same(expected, actual) -> bool:
    """Loose equality: case-insensitive, and "2" == 2, "true" == True."""
    return str(expected).strip().lower() == str(actual).strip().lower()


def score_case(case: dict, calls: list[dict]) -> tuple[bool, bool, list[str], list[str], list[str]]:
    """Returns (tool_ok, args_ok, missing_tools, unexpected_tools, arg_mismatches)."""
    called = [c["name"] for c in calls]
    required = case.get("required", [])
    allowed = set(case.get("allowed", required))

    missing = [t for t in required if t not in called]
    unexpected = sorted({t for t in called if t not in allowed})

    mismatches = []
    for tool, expected in case.get("expect_args", {}).items():
        matching_calls = [c for c in calls if c["name"] == tool]
        satisfied = any(
            all(k in c["args"] and _same(v, c["args"][k]) for k, v in expected.items())
            for c in matching_calls
        )
        if not satisfied:
            mismatches.append(f"{tool} expected {expected}")

    return (not missing and not unexpected), not mismatches, missing, unexpected, mismatches


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[index]


def summarize(results: list[CaseResult]) -> dict:
    def rate(items, predicate) -> float:
        return round(100 * sum(predicate(r) for r in items) / len(items), 1) if items else 0.0

    by_category = {}
    for category in sorted({r.category for r in results}):
        items = [r for r in results if r.category == category]
        by_category[category] = {"runs": len(items), "passed_pct": rate(items, lambda r: r.passed)}

    latencies = [r.latency_s for r in results]
    return {
        "runs": len(results),
        "cases": len({r.id for r in results}),
        "errors": sum(r.error is not None for r in results),
        "overall_pass_pct": rate(results, lambda r: r.passed),
        "tool_selection_pct": rate(results, lambda r: r.error is None and r.tool_ok),
        "argument_pct": rate(results, lambda r: r.error is None and r.args_ok),
        "avg_latency_s": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "p95_latency_s": round(percentile(latencies, 95), 2),
        "avg_llm_calls": round(sum(r.llm_calls for r in results) / len(results), 2) if results else 0.0,
        "total_prompt_tokens": sum(r.prompt_tokens for r in results),
        "total_completion_tokens": sum(r.completion_tokens for r in results),
        "by_category": by_category,
    }


def render_markdown(summary: dict, results: list[CaseResult], meta: dict) -> str:
    lines = [
        "# Agent evaluation results",
        "",
        f"- Model: `{meta['model']}` at temperature {meta['temperature']}",
        f"- Date: {meta['date']}",
        f"- {summary['cases']} cases x {meta['runs_per_case']} run(s) = {summary['runs']} runs",
        "- Flight and weather APIs are stubbed, so this measures the MODEL's behaviour: which tools it",
        "  picks and with what arguments. Latency is therefore LLM time, not Amadeus/OpenWeather time.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Overall pass rate | **{summary['overall_pass_pct']}%** |",
        f"| Tool selection correct | {summary['tool_selection_pct']}% |",
        f"| Tool arguments correct | {summary['argument_pct']}% |",
        f"| Runs that errored (LLM call failed) | {summary['errors']} |",
        f"| Avg latency per prompt | {summary['avg_latency_s']} s |",
        f"| p95 latency per prompt | {summary['p95_latency_s']} s |",
        f"| Avg LLM calls per prompt | {summary['avg_llm_calls']} |",
        f"| Total tokens (prompt / completion) | {summary['total_prompt_tokens']} / {summary['total_completion_tokens']} |",
        "",
        "## By category",
        "",
        "| Category | Runs | Pass rate |",
        "|---|---|---|",
    ]
    for category, stats in summary["by_category"].items():
        lines.append(f"| {category} | {stats['runs']} | {stats['passed_pct']}% |")

    failures = [r for r in results if not r.passed]
    lines += ["", "## Failures", ""]
    if not failures:
        lines.append("None.")
    for r in failures:
        reason = (
            [f"error: {r.error}"]
            if r.error
            else [f"missing tools {r.missing_tools}"] * bool(r.missing_tools)
            + [f"unexpected tools {r.unexpected_tools}"] * bool(r.unexpected_tools)
            + [f"args: {m}" for m in r.arg_mismatches]
        )
        lines.append(f"- `{r.id}`: \"{r.prompt}\" -> called {r.called_tools or 'nothing'}; " + "; ".join(reason))
    return "\n".join(lines) + "\n"
