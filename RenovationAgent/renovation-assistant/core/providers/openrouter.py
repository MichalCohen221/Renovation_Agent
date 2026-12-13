"""OpenRouter chat provider with a mock mode (no key / --mock: canned replies, no network)."""

from __future__ import annotations

import os
from dataclasses import dataclass

import httpx

from core.security.api_keys import resolve_openrouter_key

_URL = "https://openrouter.ai/api/v1/chat/completions"


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Completion:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class OpenRouterProvider:
    def __init__(self, model: str, max_output_tokens: int = 900,
                 budget_tokens: int | None = None, mock: bool | None = None):
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.budget_tokens = budget_tokens
        self.key = resolve_openrouter_key()
        # mock=None -> decide automatically (no key or RENOVATION_MOCK=1 -> mock)
        if mock is None:
            mock = not self.key or os.environ.get("RENOVATION_MOCK") == "1"
        self.mock = bool(mock)

    def complete(self, messages: list[dict], used_tokens: int = 0) -> Completion:
        if self.budget_tokens and used_tokens >= self.budget_tokens:
            raise BudgetExceeded(f"{used_tokens}/{self.budget_tokens} טוקנים")
        if self.mock:
            return self._mock(messages)
        payload = {"model": self.model, "messages": messages,
                   "max_tokens": self.max_output_tokens, "temperature": 0.2}
        headers = {"Authorization": f"Bearer {self.key}",
                   "X-Title": "Renovation Assistant"}
        with httpx.Client(timeout=90) as client:
            r = client.post(_URL, json=payload, headers=headers)
            r.raise_for_status()
            data = r.json()
        if data.get("error"):
            raise RuntimeError(data["error"].get("message", "שגיאה מספק המודל"))
        text = (data["choices"][0]["message"].get("content") or "").strip()
        usage = data.get("usage") or {}
        return Completion(text=text, input_tokens=int(usage.get("prompt_tokens", 0)),
                          output_tokens=int(usage.get("completion_tokens", 0)),
                          model=self.model)

    def _mock(self, messages: list[dict]) -> Completion:
        """Demo reply: echoes the start of the grounding material so the flow is visible."""
        user = messages[-1]["content"] if messages else ""
        system = messages[0]["content"] if messages else ""
        if "סכם" in system:
            text = "[הדגמה] תקציר: נשאלו שאלות על מוצרי שיפוץ, ונמצאו הצעות מחיר לדוגמה."
        elif "טיפ קנייה" in user:
            text = ("[הדגמה] לפני הקנייה כדאי לבדוק מידות, אחריות ועלות הובלה והתקנה, "
                    "ולוודא שהמחיר באתר עדיין בתוקף.")
        else:
            ctx = user.split("\n", 2)[-1].strip()
            snippet = " ".join(ctx.split())[:350]
            text = ("[הדגמה] זו תשובת דמה, בלי מודל אמיתי. כך נראה המידע שהסוכן מצא:\n\n"
                    f"{snippet}…")
        inp = sum(_estimate_tokens(m.get("content", "")) for m in messages)
        return Completion(text=text, input_tokens=inp, output_tokens=_estimate_tokens(text),
                          model=self.model)
