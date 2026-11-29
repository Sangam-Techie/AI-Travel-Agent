from unittest.mock import AsyncMock

import httpx

from src.llm_client import LLMClient, _retry_delay_seconds


def test_retry_delay_uses_groq_reset_headers():
    response = httpx.Response(429, headers={"x-ratelimit-reset-requests": "2m"})

    assert _retry_delay_seconds(response, attempt=0) == 60.0


def test_retry_delay_ignores_token_quota_reset():
    response = httpx.Response(429, headers={"x-ratelimit-reset-tokens": "5h39m50s"})

    assert _retry_delay_seconds(response, attempt=0) == 1.0


async def test_post_retries_after_retry_after_header(monkeypatch, respx_mock):
    route = respx_mock.post("https://api.groq.com/openai/v1/chat/completions").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    sleep = AsyncMock()
    monkeypatch.setattr("src.llm_client.asyncio.sleep", sleep)
    client = LLMClient()

    result = await client._post_with_retry({"model": "test"})

    assert result == {"ok": True}
    assert route.call_count == 2
    sleep.assert_awaited_once_with(7.0)
