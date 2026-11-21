import asyncio
import logging
from typing import Any

import httpx

from src.api.config import settings

logger = logging.getLogger(__name__)


class LLMClient:
    """Simple client for Groq API"""

    def __init__(self):
        self.api_key = settings.groq_api_key
        if not self.api_key:
            raise ValueError("GROQ_API_KEY is empty")

        self.base_url = "https://api.groq.com/openai/v1"
        self.model = settings.groq_model

    async def _post_with_retry(self, payload: dict, retries: int = 2) -> dict:
        """POST to the chat completions endpoint with backoff on 429/5xx."""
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
                    timeout=30.0
                )

            if response.status_code == 200:
                return response.json()

            last_response = response
            if (response.status_code == 429 or response.status_code >= 500) and attempt < retries:
                await asyncio.sleep(1.5 * (attempt + 1))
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
        data = await self._post_with_retry({
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        })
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

