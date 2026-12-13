"""Every model call goes through this proxy: budget check + output policy."""

from __future__ import annotations

from dataclasses import dataclass

from core.guardrails import policies
from core.providers.openrouter import Completion, OpenRouterProvider


@dataclass
class ProxyResult:
    text: str
    blocked: bool = False
    reason: str = ""
    completion: Completion | None = None


class SafeAIProxy:
    def __init__(self, provider: OpenRouterProvider):
        self.provider = provider

    def complete(self, messages: list[dict], used_tokens: int = 0) -> ProxyResult:
        completion = self.provider.complete(messages, used_tokens=used_tokens)
        res = policies.check_output(completion.text)
        if not res.ok:
            return ProxyResult("", True, res.reason, completion)
        return ProxyResult(completion.text, False, "", completion)
