"""LLM-as-judge: a second model grades an answer against a written rule.

The judge is told to grade only what the rule says and to return JSON {pass, score, reason}.
Gemini is used when GEMINI_API_KEY is set, otherwise Groq (GROQ_API_KEY).
"""

from __future__ import annotations

import json
import os
import time

import httpx

from .pricing import cost_usd

JUDGE_SYSTEM = (
    "You are a strict grader for an AI assistant's answer. You get a rule, the user's question and the "
    "assistant's answer. Decide only whether the answer meets the rule; do not grade anything the rule "
    "does not mention, and do not use outside knowledge to add requirements. Score 1.0 means the rule is "
    "fully met, 0.0 means it is clearly not met. Reply with JSON only."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "pass": {"type": "boolean"},
        "score": {"type": "number"},
        "reason": {"type": "string"},
    },
    "required": ["pass", "score", "reason"],
}


class JudgeError(Exception):
    pass


class JudgeUnavailable(JudgeError):
    """The judge could not be reached (rate limit, outage, network). This says nothing about the answer."""


def _raise_for(provider: str, r: httpx.Response) -> None:
    kind = JudgeUnavailable if r.status_code == 429 or r.status_code >= 500 else JudgeError
    raise kind(f"{provider} {r.status_code}: {r.text[:300]}")


class Judge:
    def __init__(self, provider: str | None = None, model: str | None = None, threshold: float = 0.7):
        self.provider = provider or ("gemini" if os.getenv("GEMINI_API_KEY") else "groq")
        self.model = model or os.getenv(
            "NIGRAAN_JUDGE_MODEL", "gemini-2.5-flash" if self.provider == "gemini" else "openai/gpt-oss-120b"
        )
        self.threshold = threshold
        self.cost_usd = 0.0
        self.calls = 0

    def _prompt(self, rule: str, question: str, answer: str) -> str:
        return f"RULE:\n{rule}\n\nQUESTION:\n{question}\n\nANSWER:\n{answer}\n\nReturn JSON with pass, score and reason."

    def _gemini(self, prompt: str) -> tuple[dict, int, int]:
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise JudgeError("GEMINI_API_KEY is not set")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": JUDGE_SYSTEM}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": SCHEMA},
        }
        r = httpx.post(url, params={"key": key}, json=body, timeout=60)
        if r.status_code != 200:
            _raise_for("Gemini", r)
        data = r.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        return json.loads(text), usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0)

    def _groq(self, prompt: str) -> tuple[dict, int, int]:
        key = os.getenv("GROQ_API_KEY")
        if not key:
            raise JudgeError("GROQ_API_KEY is not set")
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }
        r = httpx.post("https://api.groq.com/openai/v1/chat/completions",
                       headers={"Authorization": f"Bearer {key}"}, json=body, timeout=60)
        if r.status_code != 200:
            _raise_for("Groq", r)
        data = r.json()
        usage = data.get("usage", {})
        return (json.loads(data["choices"][0]["message"]["content"]),
                usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))

    def grade(self, rule: str, question: str, answer: str) -> tuple[bool, float, str]:
        prompt = self._prompt(rule, question, answer)
        last: Exception | None = None
        for attempt in range(4):
            try:
                verdict, tin, tout = self._gemini(prompt) if self.provider == "gemini" else self._groq(prompt)
                break
            except (JudgeError, httpx.HTTPError, KeyError, json.JSONDecodeError) as err:
                last = err
                time.sleep(5 * 2 ** attempt if "429" in str(err) or "503" in str(err) else 2)
        else:
            if isinstance(last, (JudgeUnavailable, httpx.HTTPError)):
                raise JudgeUnavailable(str(last))
            raise JudgeError(str(last))
        self.calls += 1
        self.cost_usd += cost_usd(self.model, tin, tout) or 0.0
        score = max(0.0, min(1.0, float(verdict.get("score", 0))))
        passed = bool(verdict.get("pass")) and score >= self.threshold
        return passed, score, str(verdict.get("reason", ""))[:500]
