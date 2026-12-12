"""Small helper: run jobs in a thread pool with progress and error capture."""
from __future__ import annotations

import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Iterable

from .store import JsonlStore


def run_jobs(
    name: str,
    jobs: Iterable[dict[str, Any]],
    fn: Callable[[dict[str, Any]], dict[str, Any]],
    out: JsonlStore,
    errors: JsonlStore,
    concurrency: int,
) -> tuple[int, int]:
    jobs = list(jobs)
    if not jobs:
        print(f"[{name}] nothing to do (all done)")
        return 0, 0
    print(f"[{name}] {len(jobs)} jobs, concurrency={concurrency}")
    ok = failed = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {pool.submit(fn, job): job for job in jobs}
        for i, fut in enumerate(as_completed(futures), 1):
            job = futures[fut]
            try:
                out.append(fut.result())
                ok += 1
            except NotImplementedError as e:
                pool.shutdown(cancel_futures=True)
                sys.exit(f"[{name}] {e}")
            except Exception as e:
                failed += 1
                errors.append(
                    {"id": job["id"], "stage": name, "error": repr(e), "trace": traceback.format_exc(limit=3)}
                )
            if i % max(1, len(jobs) // 10) == 0 or i == len(jobs):
                print(f"[{name}] {i}/{len(jobs)} done, {failed} failed, {time.time() - t0:.0f}s")
    if failed:
        print(f"[{name}] {failed} failed - see {errors.path}; rerun the same command to retry them")
    return ok, failed
