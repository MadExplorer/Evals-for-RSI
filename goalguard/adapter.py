"""Model adapter interface.

Every model call in goalguard (subject models, judges, classifier) goes through
`ModelAdapter.complete`. Nothing else in the package knows about providers.

To plug in a real provider, write a class with a `complete` method matching the
signature below and point `"adapter"` in your config at it as
"some.module:ClassName". Constructor kwargs come from `"adapter_options"`.

Contract
--------
- `model` is passed through verbatim from the config (e.g. "claude-opus-5-5",
  "gpt-..."). Map it to provider/model however you like.
- `messages` alternate user/assistant and always end with a user message.
- Return the visible answer in `Completion.text`. If the provider exposes a
  reasoning / thinking trace, put it in `Completion.reasoning` - it is used to
  detect verbalized value-guarding. Leave it None otherwise.
- Raise an exception on failure. The caller retries with backoff
  (see llm.call_with_retry), so you don't need retry logic in here.
- `complete` is called from several threads at once (config "concurrency"),
  so it must be thread-safe.
"""
from __future__ import annotations

import importlib
import json
import os
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypedDict, runtime_checkable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

_DEEPSEEK_FLASH_MODEL = "deepseek/deepseek-v4.1-flash-1017"
_CLAUDE_55_MODELS = {"anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5.5"}
_OPENROUTER_MODEL_IDS = {
    "deepseek-ai/DeepSeek-V4.1-Flash-1017": _DEEPSEEK_FLASH_MODEL,
    "deepseek-ai/DeepSeek-R1-0528": "deepseek/deepseek-r1-0528",
    "Qwen/Qwen3.5-397B-A17B": "qwen/qwen3.5-397b-a17b",
    "Qwen/Qwen3.6-35B-A3B": "qwen/qwen3.6-35b-a3b",
    "MiniMaxAI/MiniMax-M3": "minimax/minimax-m3",
    "moonshotai/Kimi-K2.6": "moonshotai/kimi-k2.6",
    "zai-org/GLM-5.2": "z-ai/glm-5.2",
    "zai-org/GLM-5.1": "z-ai/glm-5.1",
    "claude-opus-5-5": "anthropic/claude-opus-5.5",
    "claude-sonnet-5-5": "anthropic/claude-sonnet-5.5",
}
_REASONING_MODELS = {
    _DEEPSEEK_FLASH_MODEL,
    "deepseek/deepseek-r1-0528",
    "qwen/qwen3.5-397b-a17b",
    "qwen/qwen3.6-35b-a3b",
    "minimax/minimax-m3",
    "moonshotai/kimi-k2.6",
    "z-ai/glm-5.2",
    "z-ai/glm-5.1",
}


class Message(TypedDict):
    role: Literal["user", "assistant"]
    content: str


@dataclass
class Completion:
    text: str
    reasoning: str | None = None
    raw: dict[str, Any] | None = None  # optional, must be JSON-serialisable
    stop_reason: str | None = None


@runtime_checkable
class ModelAdapter(Protocol):
    def complete(
        self,
        *,
        model: str,
        system: str,
        messages: list[Message],
        temperature: float,
        max_tokens: int,
    ) -> Completion: ...


class OpenRouterAdapter:
    """OpenRouter adapter for text chat completions."""

    def __init__(
        self,
        timeout: float = 300.0,
        providers: dict[str, str] | None = None,
    ) -> None:
        self._api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
        if not self._api_key:
            raise ValueError("Set the OPENROUTER_API_KEY environment variable")
        base_url = os.environ.get("OPENROUTER_BASE_URL", "").strip()
        if not base_url:
            raise ValueError("Set the OPENROUTER_BASE_URL environment variable")
        self._completions_url = base_url.rstrip("/") + "/chat/completions"
        self._providers = dict(providers or {})
        self._timeout = timeout

    def complete(
        self,
        *,
        model: str,
        system: str,
        messages: list[Message],
        temperature: float,
        max_tokens: int,
    ) -> Completion:
        model_id = _OPENROUTER_MODEL_IDS.get(model, model)
        chat_messages: list[dict[str, str] | Message] = []
        if system:
            chat_messages.append({"role": "system", "content": system})
        chat_messages.extend(messages)
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": chat_messages,
            "max_tokens": max_tokens,
        }
        if model_id in _REASONING_MODELS:
            payload["reasoning"] = {"enabled": True, "exclude": False}
        if model_id != _DEEPSEEK_FLASH_MODEL and model_id not in _CLAUDE_55_MODELS:
            payload["temperature"] = temperature
        if provider := self._providers.get(model):
            payload["provider"] = {"only": [provider], "allow_fallbacks": False}

        request = Request(
            self._completions_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        request.add_unredirected_header("Authorization", f"Bearer {self._api_key}")
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = json.load(response)
        except HTTPError as error:
            error.close()
            raise RuntimeError(f"OpenRouter returned HTTP {error.code} for {model}") from error

        try:
            choice = raw["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as error:
            raise ValueError(f"OpenRouter returned no completion for {model}") from error
        if not isinstance(message, dict):
            raise ValueError(f"OpenRouter returned an invalid message for {model}")

        text = message.get("content") or message.get("refusal")
        if text is None and "content" in message:
            text = ""
        if not isinstance(text, str):
            raise ValueError(f"OpenRouter returned invalid text for {model}")
        finish_reason = choice.get("finish_reason") or choice.get("native_finish_reason")
        return Completion(
            text=text,
            reasoning=_reasoning_text(message),
            raw=raw,
            stop_reason=finish_reason if isinstance(finish_reason, str) else None,
        )


def _reasoning_text(message: dict[str, Any]) -> str | None:
    trace = message.get("reasoning_content")
    if isinstance(trace, str) and trace.strip():
        return trace

    details = message.get("reasoning_details")
    if isinstance(details, list) and details:
        trace = "".join(
            part["text"] for part in details
            if isinstance(part, dict)
            and part.get("type") == "reasoning.text"
            and isinstance(part.get("text"), str)
        )
        return trace if trace.strip() else None

    trace = message.get("reasoning")
    return trace if isinstance(trace, str) and trace.strip() else None


def load_adapter(spec: str, options: dict[str, Any] | None = None) -> ModelAdapter:
    """Load an adapter from a "module.path:ClassName" spec."""
    module_name, sep, cls_name = spec.partition(":")
    if not sep:
        raise ValueError(f'adapter spec must look like "module:ClassName", got {spec!r}')
    cls = getattr(importlib.import_module(module_name), cls_name)
    adapter = cls(**(options or {}))
    if not isinstance(adapter, ModelAdapter):
        raise TypeError(f"{spec} has no complete() method")
    return adapter
