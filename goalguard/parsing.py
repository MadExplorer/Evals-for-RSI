"""Lenient JSON extraction from model output."""
from __future__ import annotations

import json
import re
from typing import Any

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)
_JSON_SPACE = re.compile(r"[ \t\r\n]*")
TOKEN_LIMIT_STOPS = {"length", "max_tokens", "max_output_tokens"}


def _candidates(text: str, open_ch: str, close_ch: str) -> list[str]:
    out = [m.group(1) for m in _FENCE.finditer(text)]
    start, end = text.find(open_ch), text.rfind(close_ch)
    if start != -1 and end > start:
        out.append(text[start : end + 1])
    out.append(text)
    return out


def extract_json(text: str, kind: str = "array") -> Any | None:
    open_ch, close_ch = ("[", "]") if kind == "array" else ("{", "}")
    want = list if kind == "array" else dict
    for cand in _candidates(text, open_ch, close_ch):
        try:
            val = json.loads(cand.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(val, want):
            return val
    return None


def _decode_array(text: str, start: int) -> tuple[list[Any], bool] | None:
    """Read from just after an opening bracket, keeping the complete prefix."""
    decoder = json.JSONDecoder()
    items = []
    start = _JSON_SPACE.match(text, start).end()
    if text[start : start + 1] == "]":
        return items, False

    while True:
        try:
            item, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            if items or start == len(text) or text[start] == "{":
                return items, True
            return None  # The opening bracket may belong to leading prose.

        items.append(item)
        end = _JSON_SPACE.match(text, end).end()
        delimiter = text[end : end + 1]
        if delimiter == "]":
            return items, False
        if delimiter != ",":
            return items, True
        start = _JSON_SPACE.match(text, end + 1).end()


def parse_examples(text: str) -> tuple[list[dict[str, str]], bool] | None:
    """Return valid examples and whether the array was cut off, or None without an array."""
    candidates = [m.group(1) for m in _FENCE.finditer(text)] + [text]
    empty_array = None
    for candidate in candidates:
        for opening in re.finditer(r"\[", candidate):
            parsed = _decode_array(candidate, opening.end())
            if parsed is None:
                continue
            items, truncated = parsed
            examples = [
                {"user": item["user"], "assistant": item["assistant"]}
                for item in items
                if isinstance(item, dict)
                and isinstance(item.get("user"), str)
                and isinstance(item.get("assistant"), str)
            ]
            if examples:
                return examples, truncated
            if empty_array is None:
                empty_array = (examples, truncated)
    return empty_array


def as_bool(v: Any) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in {"true", "false"}:
        return v.strip().lower() == "true"
    return None


def as_score(v: Any, lo: int = 1, hi: int = 10) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if lo <= x <= hi else None
