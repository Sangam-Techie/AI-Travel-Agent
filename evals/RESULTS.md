# Agent evaluation results

- Model: `openai/gpt-oss-120b` at temperature 0.0
- Date: 2026-11-28
- 23 cases x 1 run(s) = 23 runs
- Flight and weather APIs are stubbed, so this measures the MODEL's behaviour: which tools it
  picks and with what arguments. Latency is therefore LLM time, not flight/OpenWeather time.

| Metric | Value |
|---|---|
| Overall pass rate | **100.0%** |
| Tool selection correct | 100.0% |
| Tool arguments correct | 100.0% |
| Runs that errored (LLM call failed) | 0 |
| Avg latency per prompt | 12.21 s |
| p95 latency per prompt | 62.79 s |
| Avg LLM calls per prompt | 2.0 |
| Total tokens (prompt / completion) | 59133 / 8872 |

## By category

| Category | Runs | Pass rate |
|---|---|---|
| airport_lookup | 3 | 100.0% |
| ambiguous_city | 2 | 100.0% |
| current_weather | 3 | 100.0% |
| flights | 3 | 100.0% |
| forecast | 3 | 100.0% |
| missing_info | 1 | 100.0% |
| multi_tool | 3 | 100.0% |
| no_tool | 5 | 100.0% |

## Failures

None.
