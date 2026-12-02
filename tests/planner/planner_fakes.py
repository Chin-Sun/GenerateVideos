"""Scripted PPAPI gateway on httpx.MockTransport for planner tests.

Responsible for: Gateway, chat_response, make_client. Not responsible for assertions.
No real network is ever opened.
Responsible for: a scripted PPAPI gateway on httpx.MockTransport for planner tests: Gateway,
chat_response and make_client.
Not responsible for: assertions, and any real network access: no socket is ever opened.
Key exports: Gateway, chat_response, make_client, SECRET.
Design and failure semantics: the gateway replays queued replies in order and records every
request, so tests can assert how many calls were made and what they carried.
"""

import json

import httpx
from pydantic import SecretStr

from drama_bot.planner.client import LLMClient

SECRET = "sk-test-SECRET-0123456789"


class Gateway:
    """Replays queued replies in order and records every request it receives."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, httpx.Response):
            return reply
        if isinstance(reply, Exception):
            raise reply
        return chat_response(reply)

    def body(self, index: int = 0) -> dict:
        return json.loads(self.requests[index].content)


def chat_response(content, finish_reason="stop", status=200):
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    body = {"choices": [{"message": {"role": "assistant", "content": text},
                         "finish_reason": finish_reason}]}
    return httpx.Response(status, json=body)


def make_client(gateway: Gateway, *, enabled=True, **kwargs) -> LLMClient:
    return LLMClient(
        enabled=enabled, base_url="https://gw.example.test/", api_key=SecretStr(SECRET),
        transport=httpx.MockTransport(gateway), **kwargs,
    )
