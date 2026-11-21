"""
Evaluate how well the agent chooses tools.

    uv run python -m evals.run_eval                       # every case once
    uv run python -m evals.run_eval --runs 3              # repeat each case (LLMs are not deterministic)
    uv run python -m evals.run_eval --case weather-1      # just one case
    uv run python -m evals.run_eval --out evals/RESULTS.md

Needs GROQ_API_KEY (and the other settings) in .env, like the app itself. The model is REAL;
the Amadeus / OpenWeather tools are replaced by stubs, so the eval is fast, cheap and does not
depend on API quota or on what flights happen to exist today.
"""
import argparse
import asyncio
import json
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

from evals.scoring import (
    CaseResult,
    extract_tool_calls,
    render_markdown,
    score_case,
    summarize,
)

CASES_FILE = Path(__file__).parent / "cases.jsonl"


# ---- stubs with the same return shape as the real tools -------------------------------


async def _search_airports(keyword: str, **_):
    return {
        "success": True,
        "query": keyword,
        "matches": [
            {"name": f"{keyword} Intl", "iata_code": keyword[:3].upper(), "type": "AIRPORT",
             "city": keyword, "country": "N/A"},
            {"name": f"{keyword} Central", "iata_code": keyword[:2].upper() + "X", "type": "AIRPORT",
             "city": keyword, "country": "N/A"},
        ],
        "count": 2,
    }


async def _search_flights(origin: str, destination: str, **_):
    return {
        "success": True,
        "origin": origin,
        "destination": destination,
        "flights": [
            {"price": "$420.00 USD", "airline": "AF", "flight_number": "AF11", "stops": 0,
             "duration": "PT7H30M", "tags": ["cheapest", "fastest"],
             "departure": {"time": "2030-01-01T10:00:00", "airport": origin},
             "arrival": {"time": "2030-01-01T22:30:00", "airport": destination},
             "layover_airports": []},
            {"price": "$510.00 USD", "airline": "DL", "flight_number": "DL264", "stops": 1,
             "duration": "PT9H10M", "layover_airports": ["AMS"],
             "departure": {"time": "2030-01-01T13:00:00", "airport": origin},
             "arrival": {"time": "2030-01-02T01:10:00", "airport": destination}},
        ],
        "count": 2,
    }


async def _get_weather(city: str, **_):
    return {"success": True, "city": city, "country": "N/A", "temperature": 18.0, "feels_like": 17.0,
            "humidity": 60, "condition": "Clouds", "description": "scattered clouds", "wind_speed": 3.0}


async def _get_weather_forecast(city: str, target_date: str | None = None, **_):
    return {"success": True, "city": city, "forecast": [
        {"date": target_date or "2030-01-01", "low": 12.0, "high": 19.0,
         "condition": "Clear", "description": "clear sky"}]}


STUB_TOOLS = {
    "search_airports": _search_airports,
    "search_flights": _search_flights,
    "get_weather": _get_weather,
    "get_weather_forecast": _get_weather_forecast,
}


def load_cases(path: Path = CASES_FILE) -> list[dict]:
    with path.open() as f:
        return [json.loads(line) for line in f if line.strip()]


def default_agent_factory():
    from src.agents.travel_agent import create_travel_agent

    agent = create_travel_agent()  # no user -> no save_itinerary tool (it needs a database)
    agent.tool_functions = dict(STUB_TOOLS)
    agent.temperature = 0.0  # as repeatable as the model allows
    return agent


async def run_case(case: dict, agent_factory: Callable = default_agent_factory) -> CaseResult:
    result = CaseResult(id=case["id"], category=case["category"], prompt=case["prompt"])
    agent = agent_factory()

    # count tokens and LLM round trips by wrapping the model call (AgentLoop does not keep usage)
    original = agent.llm.chat_with_tools

    async def counting(*args, **kwargs):
        response = await original(*args, **kwargs)
        usage = response.get("usage") or {}
        result.llm_calls += 1
        result.prompt_tokens += usage.get("prompt_tokens", 0)
        result.completion_tokens += usage.get("completion_tokens", 0)
        return response

    agent.llm.chat_with_tools = counting

    started = time.perf_counter()
    await agent.run(case["prompt"])
    result.latency_s = round(time.perf_counter() - started, 2)

    traces = agent.get_traces()
    llm_error = next((t for t in traces if t.get("event") == "llm_error"), None)
    if llm_error:
        # An LLM outage must count as a FAILURE. Otherwise a "should not call any tool" case
        # would pass just because the model never answered.
        result.error = llm_error["error"][:200]

    calls = extract_tool_calls(traces)
    result.called_tools = [c["name"] for c in calls]
    (result.tool_ok, result.args_ok, result.missing_tools,
     result.unexpected_tools, result.arg_mismatches) = score_case(case, calls)
    return result


async def run_all(
    cases: list[dict],
    runs: int = 1,
    delay_s: float = 0.0,
    agent_factory: Callable = default_agent_factory,
) -> list[CaseResult]:
    results = []
    for case in cases:
        for _ in range(runs):
            result = await run_case(case, agent_factory)
            results.append(result)
            print(f"{'PASS' if result.passed else 'FAIL'}  {case['id']:<14} "
                  f"{result.latency_s:>5.1f}s  called={result.called_tools or '-'}")
            if delay_s:
                await asyncio.sleep(delay_s)  # stay under the free tier's requests-per-minute limit
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--runs", type=int, default=1, help="repeat each case this many times")
    parser.add_argument("--delay", type=float, default=2.0, help="seconds to wait between model calls")
    parser.add_argument("--case", action="append", help="only run this case id (repeatable)")
    parser.add_argument("--out", help="write a markdown report to this path")
    args = parser.parse_args()

    from src.api.config import settings

    cases = load_cases()
    if args.case:
        cases = [c for c in cases if c["id"] in args.case]
        if not cases:
            raise SystemExit(f"No case matches {args.case}")

    results = asyncio.run(run_all(cases, runs=args.runs, delay_s=args.delay))
    summary = summarize(results)
    meta = {"model": settings.groq_model, "temperature": 0.0, "runs_per_case": args.runs,
            "date": date.today().isoformat()}
    report = render_markdown(summary, results, meta)

    print("\n" + report)
    if args.out:
        Path(args.out).write_text(report)
        print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
