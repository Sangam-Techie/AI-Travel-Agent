"""Test doubles shared by several test files."""


class FakeLLM:
    """
    Stands in for LLMClient. Returns the scripted responses in order, so a test can
    decide exactly what the "model" says and assert on what the agent does with it.
    """

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []  # every messages list the agent sent, for assertions

    async def chat_with_tools(self, messages, tools=None, temperature=0.7, max_tokens=1500):
        self.calls.append([dict(m) for m in messages])
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def text_reply(content: str) -> dict:
    """An LLM response that is a plain final answer."""
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def tool_call_reply(name: str, arguments: str, call_id: str = "call_1") -> dict:
    """An LLM response that asks the agent to call one tool."""
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": arguments},
                        }
                    ],
                }
            }
        ]
    }
