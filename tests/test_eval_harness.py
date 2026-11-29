"""Tests for the eval harness itself: does it score correctly, and can it be fooled?"""
import json

import pytest

from evals.run_eval import load_cases, run_all, run_case
from evals.scoring import CaseResult, extract_tool_calls, render_markdown, score_case, summarize
from src.agents.travel_agent import create_travel_agent
from src.tools.schemas import TOOL_MODELS
from tests.fakes import FakeLLM, text_reply, tool_call_reply

KNOWN_CATEGORIES = {
    "current_weather", "forecast", "airport_lookup", "flights",
    "ambiguous_city", "no_tool", "missing_info", "multi_tool",
}


# ---- the case file itself -----------------------------------------------------------


def test_case_file_is_well_formed():
    cases = load_cases()
    ids = [c["id"] for c in cases]
    tool_names = set(TOOL_MODELS) - {"save_itinerary"}  # not available in the eval agent

    assert len(cases) >= 20
    assert len(ids) == len(set(ids)), "duplicate case id"
    for c in cases:
        assert c["category"] in KNOWN_CATEGORIES, c["id"]
        assert set(c["required"]) <= set(c["allowed"]), f"{c['id']}: required must be allowed"
        assert set(c["allowed"]) <= tool_names, f"{c['id']}: unknown tool name"
        for tool in c.get("expect_args", {}):
            assert tool in c["required"], f"{c['id']}: expect_args for a tool that is not required"


# ---- scoring rules ------------------------------------------------------------------


def call(name, **args):
    return {"name": name, "args": args}


def test_passes_when_required_called_and_nothing_else():
    case = {"required": ["get_weather"], "allowed": ["get_weather"]}

    assert score_case(case, [call("get_weather", city="Paris")])[:2] == (True, True)


def test_missing_required_tool_fails():
    case = {"required": ["get_weather"], "allowed": ["get_weather"]}

    tool_ok, _, missing, unexpected, _ = score_case(case, [])

    assert tool_ok is False and missing == ["get_weather"] and unexpected == []


def test_calling_a_tool_outside_allowed_fails_even_if_required_ones_were_called():
    case = {"required": ["get_weather"], "allowed": ["get_weather"]}

    tool_ok, _, _, unexpected, _ = score_case(
        case, [call("get_weather", city="X"), call("search_flights", origin="A", destination="B")]
    )

    assert tool_ok is False and unexpected == ["search_flights"]


def test_a_no_tool_case_fails_if_any_tool_is_called():
    case = {"required": [], "allowed": []}

    assert score_case(case, [])[0] is True
    assert score_case(case, [call("get_weather", city="X")])[0] is False


def test_argument_matching_is_loose_about_case_and_types_but_strict_about_values():
    case = {
        "required": ["search_flights"],
        "allowed": ["search_flights"],
        "expect_args": {"search_flights": {"origin": "JFK", "adults": 2, "nonstop_only": True}},
    }

    good = [call("search_flights", origin="jfk", adults="2", nonstop_only="true")]
    wrong = [call("search_flights", origin="LAX", adults=2, nonstop_only=True)]
    absent = [call("search_flights", origin="JFK", adults=2)]  # nonstop_only never sent

    assert score_case(case, good)[1] is True
    assert score_case(case, wrong)[1] is False
    assert score_case(case, absent)[1] is False


def test_any_matching_call_satisfies_the_args_check():
    case = {"required": ["get_weather"], "allowed": ["get_weather"],
            "expect_args": {"get_weather": {"city": "Rome"}}}

    assert score_case(case, [call("get_weather", city="Madrid"), call("get_weather", city="Rome")])[1]


def test_extract_tool_calls_reads_the_models_requests_from_traces():
    traces = [
        {"iteration": 1, "role": "assistant"},
        {"event": "tool_start", "tool": "get_weather", "args": json.dumps({"city": "Paris"})},
        {"event": "tool_result", "tool": "get_weather"},
        {"event": "tool_start", "tool": "search_airports", "args": "not json"},
    ]

    assert extract_tool_calls(traces) == [
        {"name": "get_weather", "args": {"city": "Paris"}},
        {"name": "search_airports", "args": {}},
    ]


# ---- the runner, using scripted "models" --------------------------------------------


def minimal_args(case, tool):
    defaults = {
        "search_airports": {"keyword": "Paris"},
        "search_flights": {"origin": "JFK", "destination": "CDG"},
        "get_weather": {"city": "Paris"},
        "get_weather_forecast": {"city": "Paris"},
    }
    return {**defaults[tool], **case.get("expect_args", {}).get(tool, {})}


def oracle_factory(case):
    """A 'model' that does exactly what the case expects: the eval must give it 100%."""
    responses = [
        tool_call_reply(t, json.dumps(minimal_args(case, t)), f"call_{i}")
        for i, t in enumerate(case["required"])
    ] + [text_reply("done")]

    def factory():
        agent = create_travel_agent()
        agent.llm = FakeLLM(responses)
        return agent

    return factory


def lazy_factory():
    """A 'model' that never calls any tool: it must FAIL every case that needs one."""

    def factory():
        agent = create_travel_agent()
        agent.llm = FakeLLM([text_reply("I would rather just chat.")])
        return agent

    return factory


async def test_an_oracle_model_scores_100_percent_on_every_case():
    for case in load_cases():
        result = await run_case(case, oracle_factory(case))
        assert result.passed, f"{case['id']}: {result}"


async def test_a_model_that_never_calls_tools_passes_only_the_no_tool_cases():
    cases = load_cases()

    results = [await run_case(c, lazy_factory()) for c in cases]

    for case, result in zip(cases, results, strict=True):
        expects_nothing = not case["required"]
        assert result.passed == expects_nothing, case["id"]


async def test_an_llm_outage_is_a_failure_not_a_pass():
    # a no-tool case would "pass" if we only looked at which tools were called
    case = next(c for c in load_cases() if c["id"] == "none-1")

    def factory():
        agent = create_travel_agent()
        agent.llm = FakeLLM([RuntimeError("503 from provider")])
        return agent

    result = await run_case(case, factory)

    assert result.tool_ok is True  # no tool was called...
    assert result.error is not None
    assert result.passed is False  # ...but the run still fails


async def test_token_usage_and_llm_calls_are_counted():
    case = next(c for c in load_cases() if c["id"] == "weather-1")
    first = tool_call_reply("get_weather", json.dumps({"city": "Pokhara"}))
    first["usage"] = {"prompt_tokens": 100, "completion_tokens": 10}
    second = text_reply("It is 18 degrees.")
    second["usage"] = {"prompt_tokens": 150, "completion_tokens": 20}

    def factory():
        agent = create_travel_agent()
        agent.llm = FakeLLM([first, second])
        return agent

    result = await run_case(case, factory)

    assert (result.llm_calls, result.prompt_tokens, result.completion_tokens) == (2, 250, 30)


async def test_run_all_repeats_cases_and_summary_math_is_right(capsys):
    case = next(c for c in load_cases() if c["id"] == "none-2")

    results = await run_all([case], runs=3, agent_factory=oracle_factory(case))
    summary = summarize(results)

    assert summary["runs"] == 3 and summary["cases"] == 1
    assert summary["overall_pass_pct"] == 100.0
    assert summary["by_category"]["no_tool"] == {"runs": 3, "passed_pct": 100.0}


def test_summary_and_markdown_report_failures():
    passed = CaseResult(id="a", category="flights", prompt="p1", tool_ok=True, args_ok=True,
                        latency_s=1.0, llm_calls=2, prompt_tokens=10, completion_tokens=5)
    failed = CaseResult(id="b", category="flights", prompt="p2", tool_ok=False, args_ok=True,
                        called_tools=["get_weather"], missing_tools=["search_flights"],
                        unexpected_tools=["get_weather"], latency_s=3.0, llm_calls=1)

    summary = summarize([passed, failed])
    report = render_markdown(summary, [passed, failed],
                             {"model": "m", "temperature": 0.0, "runs_per_case": 1, "date": "2026-01-01"})

    assert summary["overall_pass_pct"] == 50.0
    assert summary["avg_latency_s"] == 2.0
    assert summary["p95_latency_s"] == 3.0
    assert "| Overall pass rate | **50.0%** |" in report
    assert "`b`" in report and "missing tools ['search_flights']" in report


@pytest.mark.parametrize("values, pct, expected", [([], 95, 0.0), ([5.0], 95, 5.0), ([1, 2, 3, 4], 50, 2)])
def test_percentile(values, pct, expected):
    from evals.scoring import percentile

    assert percentile(values, pct) == expected
