"""Thin call wrapper: retries with exponential backoff around any adapter."""
from __future__ import annotations

import random
import time

from .adapter import Completion, Message, ModelAdapter


def call_with_retry(
    adapter: ModelAdapter,
    *,
    model: str,
    system: str,
    messages: list[Message],
    temperature: float,
    max_tokens: int,
    retries: int = 4,
    base_delay: float = 2.0,
) -> Completion:
    for attempt in range(retries + 1):
        try:
            return adapter.complete(
                model=model,
                system=system,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except NotImplementedError:
            raise
        except Exception:
            if attempt == retries:
                raise
            time.sleep(base_delay * (2**attempt) + random.random())
    raise RuntimeError("unreachable")
