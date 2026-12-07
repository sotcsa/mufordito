"""Vékony OpenRouter kliens: újrapróbálás, modell-fallback, költségkövetés."""

from __future__ import annotations

import os
import random
import threading
import time
from dataclasses import dataclass

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, RateLimitError

OPENROUTER_URL = "https://openrouter.ai/api/v1"


class ModelRefused(Exception):
    """A modell megtagadta a fordítást vagy használhatatlan választ adott."""


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: float = 0.0
    requests: int = 0


class LLMClient:
    def __init__(self, timeout: int = 300, max_retries: int = 4):
        key = os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("Hiányzik az OPENROUTER_API_KEY környezeti változó (vagy .env).")
        self.client = OpenAI(
            base_url=OPENROUTER_URL,
            api_key=key,
            timeout=timeout,
            max_retries=0,  # saját újrapróbálás
            default_headers={"X-Title": "mufordito"},
        )
        self.max_retries = max_retries
        self.usage = Usage()
        self._lock = threading.Lock()

    def chat(self, model: str, messages: list[dict], temperature: float, max_tokens: int) -> str:
        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.client.chat.completions.create(
                    model=model,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    extra_body={"usage": {"include": True}},
                )
                self._track(resp)
                choice = resp.choices[0] if resp.choices else None
                text = (choice.message.content or "") if choice else ""
                if choice and choice.finish_reason in ("content_filter",):
                    raise ModelRefused(f"{model}: content_filter")
                if not text.strip():
                    raise ModelRefused(f"{model}: üres válasz")
                return text
            except (RateLimitError, APITimeoutError, APIConnectionError) as e:
                last_err = e
            except APIStatusError as e:
                if e.status_code in (400, 401, 402, 403, 404):
                    # rossz kérés / kulcs / kredit / moderáció: nincs értelme ugyanígy újrapróbálni
                    raise ModelRefused(f"{model}: HTTP {e.status_code}: {e.message}") from e
                last_err = e
            time.sleep(min(60, 2 ** attempt + random.random()))
        raise ModelRefused(f"{model}: {self.max_retries + 1} próbálkozás után sem sikerült: {last_err}")

    def _track(self, resp) -> None:
        u = getattr(resp, "usage", None)
        with self._lock:
            self.usage.requests += 1
            if u is None:
                return
            self.usage.prompt_tokens += u.prompt_tokens or 0
            self.usage.completion_tokens += u.completion_tokens or 0
            cost = getattr(u, "cost", None)
            if cost is None and getattr(u, "model_extra", None):
                cost = u.model_extra.get("cost")
            self.usage.cost += float(cost or 0)
