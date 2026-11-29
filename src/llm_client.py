import asyncio
import logging
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from src.api.config import settings

logger = logging.getLogger(__name__)


def _retry_delay_seconds(response: httpx.Response, attempt: int) -> float:
    """Use request retry/reset headers with a bounded delay, otherwise exponential backoff."""
    delays = []

    retry_after = response.headers.get("Retry-After")
    if retry_after:
        try:
            delays.append(max(0.0, float(retry_after)))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(retry_after)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=UTC)
                delays.append(max(0.0, (retry_at - datetime.now(UTC)).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                pass

    # Groq uses values such as "2s" or "1m2.5s" for rate-limit reset headers.
    value = response.headers.get("x-ratelimit-reset-requests", "").strip().lower()
    if value:
        try:
            delays.append(max(0.0, float(value)))
        except ValueError:
            units = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
            parts = re.findall(r"(\d+(?:\.\d+)?)(ms|s|m|h)", value)
            if parts:
                delays.append(sum(float(amount) * units[unit] for amount, unit in parts))

    if delays:
        return min(max(delays), 60.0)
    return float(min(2**attempt, 30))


class LLMClient:
    """Simple client for Groq API"""

    def __init__(self):
        self.api_key = settings.groq_api_key
        if not self.api_key:
            raise ValueError("GROQ_API_KEY is empty")

        self.base_url = "https://api.groq.com/openai/v1"
        self.model = settings.groq_model

    async def _post_with_retry(self, payload: dict, retries: int = 2) -> dict:
        """POST to chat completions, honoring upstream backoff on 429/5xx responses."""
        last_response = None
        for attempt in range(retries + 1):
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=30.0,
                )

            if response.status_code == 200:
                return response.json()

            last_response = response
            if (response.status_code == 429 or response.status_code >= 500) and attempt < retries:
                delay = _retry_delay_seconds(response, attempt)
                logger.warning(
                    "LLM API returned %s; retrying in %.2f seconds", response.status_code, delay
                )
                await asyncio.sleep(delay)
                continue

            logger.error("LLM API error %s: %s", response.status_code, response.text[:300])
            response.raise_for_status()

        # Should be unreachable, but keeps control flow explicit
        last_response.raise_for_status()

    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 1500,
    ) -> str:
        """Send messages to LLM and get response.

        Args:
            messages: List of message dicts with 'role' and 'content'
            temperature: Creativity (0.0 = focused, 2.0 = creative)
            max_tokens: Cap on generated tokens

        Returns:
            The assistant's response text
        """
        data = await self._post_with_retry(
            {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        return data["choices"][0]["message"]["content"]

    async def chat_with_tools(
        self,
        messages: list[dict[str, str]],
        tools: list[dict] | None = None,
        temperature: float = 0.7,
        max_tokens: int = 1500,
    ) -> dict[str, Any]:
        """
        Send messages with tool definitions to LLM.

        Args:
            messages: Conversation history
            tools: Available tool definitions
            temperature: Creativity level
            max_tokens: Cap on generated tokens

        Returns:
            Full response including tool calls if any
        """
        request_body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if tools:
            request_body["tools"] = tools
            request_body["tool_choice"] = "auto"

        return await self._post_with_retry(request_body)
