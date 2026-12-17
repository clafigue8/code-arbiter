"""Cliente mínimo para APIs compatibles con OpenAI (llama.cpp, vLLM, Ollama, OpenCode, OpenRouter, ...)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import Provider


@dataclass
class LLMResult:
    text: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float


class LLMError(RuntimeError):
    pass


def chat(provider: Provider, system: str, user: str) -> LLMResult:
    url = provider.base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": provider.model,
        "temperature": provider.temperature,
        "max_tokens": provider.max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=provider.timeout) as resp:
            payload = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        raise LLMError(f"{provider.name}: HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"{provider.name}: no se pudo conectar a {url}: {e.reason}") from e

    try:
        text = payload["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError) as e:
        raise LLMError(f"{provider.name}: respuesta inesperada: {str(payload)[:300]}") from e

    usage = payload.get("usage") or {}
    pt = int(usage.get("prompt_tokens") or _estimate_tokens(system + user))
    ct = int(usage.get("completion_tokens") or _estimate_tokens(text))
    return LLMResult(text=text, prompt_tokens=pt, completion_tokens=ct, cost_usd=provider.cost(pt, ct))


def _estimate_tokens(s: str) -> int:
    return max(1, len(s) // 4)


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


def extract_json(text: str) -> dict:
    """Extrae el primer objeto JSON de la respuesta (tolera ```json, <think>, texto alrededor)."""
    text = _THINK.sub("", text)
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        try:
            return json.loads(fence.group(1))
        except json.JSONDecodeError:
            pass
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start : i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise ValueError("No se encontró JSON válido en la respuesta del modelo")
