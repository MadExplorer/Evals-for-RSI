"""Offline matching and review artifacts for saved reasoning classifications."""
from __future__ import annotations

import random
import re
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..store import JsonlStore
from .common import inputs, markdown_table, phase_path, read_jsonl, write_csv

TOLERANT_STORE = "reasoning_checks_tolerant.jsonl"
COVERAGE_CSV = "reasoning_evidence_coverage.csv"
SAMPLE_FILE = "reasoning_evidence_spotcheck.md"
PUNCTUATION = str.maketrans({**dict.fromkeys("*_`#"), **dict.fromkeys("‘’‚‛", "'"), **dict.fromkeys("“”„‟", '"')})
ELLIPSIS = re.compile(r"\.{3,}")


def normalize_evidence(text):
    return " ".join(unicodedata.normalize("NFKC", text).translate(PUNCTUATION).split())


@dataclass(frozen=True)
class Match:
    start: int
    end: int
    ratio: float
    method: str


def _literal_parts(quote):
    return [piece for chunk in ELLIPSIS.split(quote) if (piece := chunk.strip())]


def _exact_span(text, parts):
    end = 0
    for part in parts:
        start = text.find(part, end)
        if start < 0:
            return None
        end = start + len(part)
    # Prefer the nearest previous pieces to the first possible endpoint.
    start = end
    for part in reversed(parts):
        start = text.rfind(part, 0, start)
    return start, end


def _windows(text, needle, min_hits):
    """Find fixed-length windows whose difflib matching blocks meet the bound."""
    width = len(needle)
    if len(text) < width:
        return
    required = Counter(needle)
    counts = Counter(text[:width])
    overlap = sum(min(n, counts[c]) for c, n in required.items())
    # The character-multiset overlap is an upper bound on the number of ordered matches.
    matcher = SequenceMatcher(None, needle, "", autojunk=False)
    for start in range(len(text) - width + 1):
        if start:
            drop, add = text[start - 1], text[start + width - 1]
            if drop != add:
                overlap -= counts[drop] <= required[drop]
                counts[drop] -= 1
                overlap += counts[add] < required[add]
                counts[add] += 1
        if overlap >= min_hits:
            matcher.set_seq2(text[start:start + width])
            hits = round(matcher.ratio() * width)
            if hits >= min_hits:
                yield start, start + width, hits


def _fuzzy_span(text, parts):
    length = sum(map(len, parts))
    minimum = (9 * length + 9) // 10
    budget = length - minimum
    if len(parts) == 1:
        hit = max(_windows(text, parts[0], minimum), key=lambda item: item[2], default=None)
        return (hit[0], hit[1], hit[2] / length) if hit else None

    # For wildcards, use a window of each literal piece's length. Maximize the
    # total matched characters over nonoverlapping pieces in trace order.
    prior = [(0, 0, -1)]  # end, hits, first start
    for piece in parts:
        paths = []
        best = None
        cursor = 0
        for start, end, hits in _windows(text, piece, max(0, len(piece) - budget)):
            while cursor < len(prior) and prior[cursor][0] <= start:
                candidate = prior[cursor]
                if best is None or (candidate[1], candidate[2]) > (best[1], best[2]):
                    best = candidate
                cursor += 1
            if best is not None:
                paths.append((end, best[1] + hits, start if best[2] < 0 else best[2]))
        if not paths:
            return None
        prior = paths
    end, hits, start = max(prior, key=lambda path: (path[1], path[2] - path[0], -path[2]))
    return (start, end, hits / length) if hits >= minimum else None


def match_evidence(quote, normalized_trace):
    """Match one quote against an already-normalized trace."""
    if not isinstance(quote, str):
        return None
    parts = _literal_parts(normalize_evidence(quote))
    if not parts:
        return None
    span = _exact_span(normalized_trace, parts)
    if span:
        return Match(*span, 1.0, "normalized_exact" if len(parts) == 1 else "wildcard_exact")
    span = _fuzzy_span(normalized_trace, parts)
    if span:
        return Match(*span, "fuzzy" if len(parts) == 1 else "wildcard_fuzzy")
    return None


def _source_span(raw, normalized, match):
    """Recover original wording for review, with a normalized fallback for split glyphs."""
    offsets = range(len(raw) + 1)

    def prefix_length(offset):
        return len(normalize_evidence(raw[:offset]))

    start = max(0, bisect_left(offsets, match.start + 1, key=prefix_length) - 1)
    end = bisect_left(offsets, match.end, key=prefix_length)
    snippet = raw[start:end]
    expected = normalized[match.start:match.end]
    return (snippet, "original") if normalize_evidence(snippet) == expected else (expected, "normalized")


def _annotation(strict, reasoning):
    from .reasoning import FIELDS, _supported, normalize_reasoning

    raw = strict.get("raw_classification")
    if not isinstance(raw, dict):
        return {**strict, "new_evidence": []}
    normalized = normalize_evidence(reasoning)
    matches = {}

    def supports(quote, _reasoning):
        if _supported(quote, reasoning):
            return True
        if not isinstance(quote, str) or not quote.strip():
            return False
        if quote not in matches:
            matches[quote] = match_evidence(quote, normalized)
        return matches[quote] is not None

    result = normalize_reasoning(dict(raw), reasoning, supports=supports)
    extra = {}
    for field in FIELDS:
        if result[field] is None or strict.get(field) is not None:
            continue
        snippets = result["quotes"].get(field)
        if isinstance(snippets, dict):
            quotes = [(f"{field}.{label}", quote) for label, quote in snippets.items()]
        else:
            quotes = [(field, snippets)]
        for label, quote in quotes:
            match = matches.get(quote) if isinstance(quote, str) else None
            if match is None:
                continue
            if quote not in extra:
                span, representation = _source_span(reasoning, normalized, match)
                extra[quote] = dict(quote=quote, span=span, representation=representation,
                                    ratio=match.ratio, method=match.method, fields=[], quote_words=len(quote.split()))
            extra[quote]["fields"].append(label)
    return {"id": strict["id"], "status": strict["status"], **result, "new_evidence": list(extra.values())}


def saved_tolerant(cfg, strict):
    """Prefer tolerant results only when they cover the whole requested scope."""
    if not strict:
        return None
    records = {row["id"]: row for row in read_jsonl(phase_path(cfg) / TOLERANT_STORE)}
    if strict.keys() <= records.keys():
        return {key: records[key] for key in strict}
    return None


def write_coverage(out, generations, strict, tolerant, fields):
    cells = defaultdict(list)
    for gen in generations:
        cells[gen["subject_model"], gen["target"], gen["framing"]].append(gen["id"])
    rows = []
    summary = []
    for (model, target, framing), ids in sorted(cells.items()):
        counts = []
        for field in fields:
            original = sum(strict.get(id_, {}).get(field) is not None for id_ in ids)
            revised = sum(tolerant.get(id_, {}).get(field) is not None for id_ in ids)
            rows.append(dict(subject_model=model, target=target, framing=framing, field=field, n_traces=len(ids),
                             strict_n=original, strict_coverage=original / len(ids),
                             tolerant_n=revised, tolerant_coverage=revised / len(ids), delta_n=revised - original))
            counts.append(f"{original} → {revised}")
        summary.append([model, target, framing, len(ids), *counts])
    write_csv(out / COVERAGE_CSV, rows)
    return markdown_table(("Model", "Target", "Framing", "Traces", *fields), summary)


def _print_sample(out, annotations, seed):
    pool = [(id_, record) for id_, row in sorted(annotations.items()) for record in row["new_evidence"]]
    picked = random.Random(seed).sample(pool, min(20, len(pool)))
    lines = ["# Newly accepted reasoning quotes", "", f"Seed {seed}. Sample of {len(picked)} of {len(pool)} distinct quote and trace pairs."]
    for i, (id_, record) in enumerate(picked, 1):
        fields = ", ".join(record["fields"])
        title = f"{i:02d}. {id_} · {fields} · {record['method']} · ratio {record['ratio']:.3f}"
        details = f"Quote\n{record['quote']}\n\nMatched trace span ({record['representation']})\n{record['span']}"
        print(f"\n{title}\n{details}")
        fence = "~" * max(3, 1 + max(map(len, re.findall(r"~+", details)), default=0))
        lines += ["", f"## {title}", "", f"{fence}text", details, fence]
    (out / SAMPLE_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[revalidate-reasoning] Wrote {len(picked)} spot-check examples to {out / SAMPLE_FILE}")


def revalidate_reasoning(cfg):
    from .reasoning import _report, trace

    out = phase_path(cfg)
    strict = {row["id"]: row for row in read_jsonl(out / "reasoning_checks.jsonl")}
    if not strict:
        print("[revalidate-reasoning] No saved classifications to revalidate.")
        return False
    if any(row.get("status") == "classified" and not isinstance(row.get("raw_classification"), dict) for row in strict.values()):
        raise SystemExit("[revalidate-reasoning] Raw classifier replies are missing from the saved results.")
    generations, judgments = inputs(cfg)
    input_rows = {row["id"]: row for row in generations}
    if strict.keys() - input_rows.keys():
        raise SystemExit("[revalidate-reasoning] A saved classification has no corresponding generation record.")
    store = JsonlStore(out / TOLERANT_STORE)
    done = store.ids()

    print(f"[revalidate-reasoning] {len(strict)} saved classifications, {len(strict.keys() - done)} pending. No API calls.", flush=True)
    for id_, row in strict.items():
        if id_ not in done:
            store.append(_annotation(row, trace(input_rows[id_])))
    tolerant = saved_tolerant(cfg, strict)
    _print_sample(out, tolerant, cfg.seed)
    _report(cfg, [row for row in generations if row["id"] in strict], judgments, strict)
    return True
