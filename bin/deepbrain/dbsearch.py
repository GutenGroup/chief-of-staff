#!/usr/bin/env python3
"""Keyword search across all areas the user can see."""

import re
from pathlib import Path
from typing import List, Tuple

from dblib import areas_from_config, load_config, read_frontmatter


STOPWORDS = {
    "about", "after", "again", "also", "any", "are", "because", "been",
    "before", "being", "between", "both", "but", "can", "could", "did", "do",
    "does", "doing", "done", "each", "else", "from", "had", "has", "have",
    "having", "here", "how", "into", "its", "just", "more", "most", "much",
    "must", "never", "only", "other", "over", "same", "should", "some", "such",
    "than", "that", "the", "their", "them", "then", "there", "these", "they",
    "this", "those", "through", "under", "very", "was", "well", "were", "what",
    "when", "where", "which", "while", "who", "whom", "why", "will", "with",
    "would", "you", "your",
}


def tokenize(text: str) -> List[str]:
    return [w.lower() for w in re.findall(r"[A-Za-z0-9]+", text) if len(w) >= 4 and w.lower() not in STOPWORDS]


def score_file(path: Path, query_terms: List[str]) -> Tuple[int, List[str]]:
    fm, body = read_frontmatter(path)
    text = body.lower()
    hits: List[str] = []
    score = 0
    for term in query_terms:
        c = text.count(term.lower())
        if c:
            score += c * 2
            for line in body.splitlines():
                if term.lower() in line.lower():
                    hits.append(line.strip()[:120])
                    break
    for key in ("title", "entity"):
        if key in fm and any(term.lower() in fm[key].lower() for term in query_terms):
            score += 5
    return score, hits


def gather_search_files(area_path: Path) -> List[Path]:
    files = []
    for p in sorted(area_path.rglob("*.md")):
        if p.name in ("MANIFEST.md", "START_HERE.md"):
            continue
        files.append(p)
    return files


def search(query: str, limit: int = 5) -> List[Tuple[str, str, int]]:
    terms = tokenize(query)
    if len(terms) < 2:
        return []
    cfg = load_config()
    if not cfg:
        return []
    scored: List[Tuple[int, Path, str]] = []
    seen_paths: set = set()
    for name, area_path in areas_from_config(cfg):
        for p in gather_search_files(area_path):
            if p in seen_paths:
                continue
            seen_paths.add(p)
            sc, hits = score_file(p, terms)
            if sc > 0 and hits:
                scored.append((sc, p, hits[0]))
    scored.sort(key=lambda x: (-x[0], str(x[1])))
    out = []
    for sc, p, line in scored[:limit]:
        rel = p.relative_to(Path(cfg["brain_root"])).as_posix()
        out.append((rel, line, sc))
    return out


def run(query: str, limit: int = 5) -> int:
    results = search(query, limit)
    for rel, line, _ in results:
        print(f"{rel} | {line}")
    if not results:
        print("No matches.")
    return 0
