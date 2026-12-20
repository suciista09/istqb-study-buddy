"""Measure recall@5 of the search on the question set QA writes.

Run with: uv run python -m app.eval_search
Each line of tests/acceptance/search_questions.jsonl is an object with
"question", "cert" and "section": the section a learner should find.
A question is a hit if one of the top 5 results (searched across all
syllabi) has that cert and section.
"""

import json
import sys
from pathlib import Path

from app.search import CHUNKS_PATH, CERTS, SearchError, search

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS_PATH = ROOT / "tests" / "acceptance" / "search_questions.jsonl"
K = 5


def load_questions(path: Path = QUESTIONS_PATH) -> list[dict]:
    """Return the questions in the JSON lines file. Raise SearchError if it is missing."""
    if not path.exists():
        raise SearchError(f"{path.name} not found, QA writes it for story #4")
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def is_hit(results: list[dict], cert: str, section: str) -> bool:
    """Return True if any result has the expected cert and section."""
    return any(row["cert"] == cert and row["section"] == section for row in results)


def evaluate(questions: list[dict], path: Path = CHUNKS_PATH) -> tuple[dict, list[dict]]:
    """Return (hits and totals per cert, missed questions) for the question set."""
    totals = {cert: [0, 0] for cert in CERTS}
    missed = []
    for item in questions:
        results = search(item["question"], k=K, path=path)
        counts = totals.setdefault(item["cert"], [0, 0])
        counts[1] += 1
        if is_hit(results, item["cert"], item["section"]):
            counts[0] += 1
        else:
            missed.append({**item, "top": [f"{r['cert']} {r['section']}" for r in results]})
    return totals, missed


def format_report(totals: dict, missed: list[dict]) -> str:
    """Return the printed report: recall per cert, overall, then the missed questions."""
    lines = []
    all_hits = all_total = 0
    for cert, (hits, total) in totals.items():
        if total:
            lines.append(f"recall@{K} {cert}: {hits}/{total} = {hits / total:.0%}")
        all_hits += hits
        all_total += total
    if all_total:
        lines.append(f"recall@{K} overall: {all_hits}/{all_total} = {all_hits / all_total:.0%}")
    if missed:
        lines.append("missed:")
        for item in missed:
            lines.append(f"  [{item['cert']} {item['section']}] {item['question']}")
            lines.append(f"    top {K}: {', '.join(item['top']) or 'no results'}")
    return "\n".join(lines)


def main() -> int:
    """Run the evaluation and print the report. Return an exit code."""
    try:
        questions = load_questions()
        totals, missed = evaluate(questions)
    except SearchError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(format_report(totals, missed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
