"""Append-only, thread-safe JSONL store keyed by record "id" (makes stages resumable)."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Iterator


class JsonlStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def __iter__(self) -> Iterator[dict[str, Any]]:
        if not self.path.exists():
            return
        with self.path.open() as f:
            for line in f:
                line = line.strip()
                if line:
                    yield json.loads(line)

    def ids(self) -> set[str]:
        return {r["id"] for r in self}

    def append(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False)
        with self._lock, self.path.open("a") as f:
            f.write(line + "\n")
