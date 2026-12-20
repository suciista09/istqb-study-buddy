"""Keyword search (BM25) over the syllabus chunks in data/processed/chunks.jsonl.

Run with: uv run python -m app.search "what is a test oracle" [--cert CTFL]
Needs the chunks first: uv run python -m app.download, then uv run python -m app.ingest
"""

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHUNKS_PATH = ROOT / "data" / "processed" / "chunks.jsonl"
CERTS = ("CTFL", "CT-AI", "CT-GenAI")
K1 = 1.5
B = 0.75
SNIPPET_CHARS = 150
WORD = re.compile(r"[^\W_]+")


class SearchError(Exception):
    """A question the search cannot answer. The message tells the user what to do."""


def tokenize(text: str) -> list[str]:
    """Lowercase the text and split it into words. Punctuation and hyphens split words."""
    return WORD.findall(text.casefold())


def load_chunks(path: Path = CHUNKS_PATH) -> list[dict]:
    """Return every chunk in the JSON lines file. Raise SearchError if the file is missing."""
    if not path.exists():
        raise SearchError(
            f"{path.name} not found. Run: uv run python -m app.download, "
            "then: uv run python -m app.ingest"
        )
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def resolve_cert(cert: str | None) -> str | None:
    """Return the canonical cert name for a user's input, or None for all syllabi.

    Matching ignores case. Raise SearchError, listing the valid certs, if unknown.
    """
    if cert is None:
        return None
    by_name = {name.casefold(): name for name in CERTS}
    if cert.casefold() not in by_name:
        raise SearchError(f"unknown cert '{cert}'. Valid certs: {', '.join(CERTS)}")
    return by_name[cert.casefold()]


def chunk_terms(chunk: dict) -> list[str]:
    """Return the words a chunk is matched on: its title and its text."""
    return tokenize(f"{chunk['title']} {chunk['text']}")


def idf(term: str, doc_freq: Counter, doc_count: int) -> float:
    """Return the BM25 inverse document frequency of a term."""
    n = doc_freq[term]
    return math.log(1 + (doc_count - n + 0.5) / (n + 0.5))


def bm25_score(query: list[str], terms: list[str], doc_freq: Counter,
               doc_count: int, avg_len: float) -> float:
    """Return the BM25 score of one chunk (given its terms) for the query terms."""
    counts = Counter(terms)
    length = len(terms)
    score = 0.0
    for term in set(query):
        freq = counts[term]
        if freq == 0:
            continue
        norm = freq + K1 * (1 - B + B * length / avg_len)
        score += idf(term, doc_freq, doc_count) * freq * (K1 + 1) / norm
    return score


def rank_chunks(question: str, chunks: list[dict], k: int) -> list[dict]:
    """Return up to k chunks that match the question, best first, each with a 'score'."""
    query = tokenize(question)
    docs = [chunk_terms(chunk) for chunk in chunks]
    if not docs:
        return []
    doc_freq = Counter(term for terms in docs for term in set(terms))
    avg_len = sum(len(terms) for terms in docs) / len(docs) or 1.0
    scored = []
    for chunk, terms in zip(chunks, docs):
        score = bm25_score(query, terms, doc_freq, len(docs), avg_len)
        if score > 0:
            scored.append({**chunk, "score": round(score, 4)})
    scored.sort(key=lambda row: row["score"], reverse=True)
    return scored[:k]


def search(question: str, cert: str | None = None, k: int = 5,
           path: Path = CHUNKS_PATH) -> list[dict]:
    """Return up to k syllabus chunks most relevant to the question, best first.

    Each result is a chunk dict with a 'score' field. Pass cert to search one
    syllabus only. Raise SearchError for an empty question, an unknown cert, or
    missing chunks.
    """
    if not tokenize(question):
        raise SearchError("the question is empty")
    wanted = resolve_cert(cert)
    chunks = load_chunks(path)
    if wanted is not None:
        chunks = [chunk for chunk in chunks if chunk["cert"] == wanted]
    return rank_chunks(question, chunks, k)


def format_result(rank: int, row: dict) -> str:
    """Return the printed lines for one search result."""
    text = row["text"]
    snippet = text[:SNIPPET_CHARS] + ("..." if len(text) > SNIPPET_CHARS else "")
    header = (f"{rank}. [{row['cert']}] {row['section']} {row['title']} "
              f"(page {row['page']}, score {row['score']})")
    return f"{header}\n   {snippet}"


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser for the search tool."""
    parser = argparse.ArgumentParser(description="Search the ISTQB syllabi.")
    parser.add_argument("question", help="the question, in your own words")
    parser.add_argument("--cert", help=f"search one syllabus only: {', '.join(CERTS)}")
    return parser


def main(argv: list[str] | None = None, path: Path = CHUNKS_PATH) -> int:
    """Print the search results for the command line question. Return an exit code."""
    args = build_parser().parse_args(argv)
    try:
        results = search(args.question, args.cert, path=path)
    except SearchError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if not results:
        print("no matching syllabus sections")
        return 0
    for rank, row in enumerate(results, start=1):
        print(format_result(rank, row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
