"""Ask Claude each sample exam question and score the answers.

Each question is answered from the top 5 syllabus sections of its own syllabus
(app/search.py). Claude records its letters with a tool call, the same pattern as
app/answer.py. A question is right only when the picked letters equal the key.

Results go to results/exam_check.jsonl. They hold letters and section numbers only,
never question text.

Run with: uv run python -m app.exam_check [--exam ctfl-exam-a] [--limit N]
Needs ANTHROPIC_API_KEY, data/processed/exams.jsonl (app.exams) and the chunks (app.search).
"""

import argparse
import json
import sys
from pathlib import Path

import anthropic

from app.answer import MODEL, AnswerError, format_sections, make_client
from app.search import CHUNKS_PATH, SearchError, search

ROOT = Path(__file__).resolve().parents[1]
EXAMS_PATH = ROOT / "data" / "processed" / "exams.jsonl"
RESULTS_PATH = ROOT / "results" / "exam_check.jsonl"
TOP_K = 5
PASS_PERCENT = 65
MAX_TOKENS = 1024
TOOL_NAME = "record_choice"
LETTERS = ["a", "b", "c", "d", "e"]
# Claude Haiku 5.5, prompts up to 100K tokens, checked 28 Dec 2026.
# USD per million tokens: input, output, cache write, cache read.
PRICE_PER_MTOK: dict[str, float] | None = {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01}
INSTRUCTIONS = """You answer ISTQB sample exam questions.
Use only the numbered sections the user gives you. Never use general knowledge.
Pick the option letter or letters the sections support. If the question says Select TWO, pick exactly two.
Record your pick with the record_choice tool and list the section numbers you used."""
TOOL = {
    "name": TOOL_NAME,
    "description": "Record the letter(s) picked for the question and the section numbers used.",
    "input_schema": {
        "type": "object",
        "properties": {
            "picked": {"type": "array", "items": {"type": "string", "enum": LETTERS}},
            "cited_sections": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["picked", "cited_sections"],
    },
}


def load_questions(path: Path = EXAMS_PATH) -> list[dict]:
    """Return every question row from exams.jsonl. Raise FileNotFoundError if it is missing."""
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def select_questions(rows: list[dict], exam: str | None, limit: int | None) -> list[dict]:
    """Return the questions to run: one exam if given, and the first limit questions of each exam."""
    chosen = [row for row in rows if exam is None or row["exam_id"] == exam]
    if limit is None:
        return chosen
    counts: dict[str, int] = {}
    kept = []
    for row in chosen:
        if counts.get(row["exam_id"], 0) < limit:
            kept.append(row)
            counts[row["exam_id"]] = counts.get(row["exam_id"], 0) + 1
    return kept


def build_query(row: dict) -> str:
    """Return the text used to search the syllabi: the question and its options."""
    options = " ".join(f"{letter}) {text}" for letter, text in row["options"].items())
    return f"{row['question']} {options}"


def build_request(row: dict, sections: list[dict]) -> dict:
    """Return the Messages API arguments for one question. The cacheable instructions come first."""
    options = "\n".join(f"{letter}) {text}" for letter, text in row["options"].items())
    pick_text = "Select TWO" if row["pick"] == 2 else "Select ONE"
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": INSTRUCTIONS, "cache_control": {"type": "ephemeral"}}],
        "tools": [TOOL],
        "tool_choice": {"type": "tool", "name": TOOL_NAME},
        "messages": [{
            "role": "user",
            "content": (f"Sections:\n\n{format_sections(sections)}\n\n"
                        f"Question: {row['question']}\n{options}\n{pick_text}."),
        }],
    }


def read_choice(response) -> dict | None:
    """Return the tool input Claude recorded, or None if there is no tool call."""
    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == TOOL_NAME:
            return dict(block.input)
    return None


def add_usage(totals: dict, usage) -> None:
    """Add one response's token counts to the running totals."""
    for field in totals:
        totals[field] += int(getattr(usage, field, 0) or 0)


def new_usage() -> dict:
    """Return zeroed token totals for the run."""
    return {"input_tokens": 0, "output_tokens": 0,
            "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}


def cited_list(cited, sections: list[dict]) -> list[dict]:
    """Return {cert, section} for each valid section number Claude cited, dropping invented ones."""
    found, seen = [], set()
    for number in cited if isinstance(cited, list) else []:
        if isinstance(number, bool) or not isinstance(number, int):
            continue
        if not 1 <= number <= len(sections) or number in seen:
            continue
        seen.add(number)
        found.append({"cert": sections[number - 1]["cert"], "section": sections[number - 1]["section"]})
    return found


def score(picked: list[str], correct: list[str]) -> bool:
    """Return True only when the picked letters equal the key exactly."""
    return sorted(picked) == sorted(correct)


def ask_claude(client, row: dict, sections: list[dict], usage: dict) -> dict:
    """Ask Claude for one question. Return {picked, cited_sections, error}. Never raises for API failures."""
    try:
        response = client.messages.create(**build_request(row, sections))
    except anthropic.APIError as error:
        return {"picked": [], "cited_sections": [], "error": f"API call failed: {error}"}
    add_usage(usage, getattr(response, "usage", None))
    choice = read_choice(response)
    if choice is None:
        return {"picked": [], "cited_sections": [], "error": "no tool call"}
    picked = choice.get("picked")
    picked = [str(letter) for letter in picked] if isinstance(picked, list) else []
    return {"picked": picked, "cited_sections": cited_list(choice.get("cited_sections"), sections), "error": None}


def check_question(client, row: dict, usage: dict, path: Path = CHUNKS_PATH) -> dict:
    """Return the result row for one question: picked letters, key, right or wrong, and cited sections."""
    sections = search(build_query(row), row["cert"], k=TOP_K, path=path)
    if not sections:
        answer = {"picked": [], "cited_sections": [], "error": "no matching syllabus sections"}
    else:
        answer = ask_claude(client, row, sections, usage)
    right = answer["error"] is None and score(answer["picked"], row["correct"])
    return {"exam_id": row["exam_id"], "number": row["number"], "picked": answer["picked"],
            "correct": sorted(row["correct"]), "right": right,
            "cited_sections": answer["cited_sections"], "error": answer["error"]}


def summarize(results: list[dict]) -> dict:
    """Return {total, right, percent, passed} for a list of results from one exam.

    The PASS check uses the exact score (integer maths). The printed percent is cut
    (not rounded) to one decimal, so 1299 of 2000 shows 64.9%, never 65.0%.
    """
    total = len(results)
    right = sum(1 for result in results if result["right"])
    percent = (1000 * right // total) / 10 if total else 0.0
    passed = total > 0 and 100 * right >= PASS_PERCENT * total
    return {"total": total, "right": right, "percent": percent, "passed": passed}


def format_summary(exam_id: str, summary: dict) -> str:
    """Return the printed score line for one exam."""
    verdict = "PASS" if summary["passed"] else "FAIL"
    return (f"{exam_id}: {summary['right']}/{summary['total']} right, "
            f"{summary['percent']}% {verdict}")


def cost_usd(usage: dict) -> float | None:
    """Return the cost in USD from the token totals, or None while the prices are not set."""
    if PRICE_PER_MTOK is None:
        return None
    return sum(usage[field] * PRICE_PER_MTOK[name] / 1_000_000 for field, name in (
        ("input_tokens", "input"), ("output_tokens", "output"),
        ("cache_creation_input_tokens", "cache_write"), ("cache_read_input_tokens", "cache_read")))


def write_results(results: list[dict], path: Path = RESULTS_PATH) -> None:
    """Write one JSON line per result, replacing the file from any earlier run."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for result in results:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")


def run(rows: list[dict], client, usage: dict, path: Path = CHUNKS_PATH) -> list[dict]:
    """Check every question in rows, in order, and return the result rows."""
    results = []
    for row in rows:
        results.append(check_question(client, row, usage, path))
    return results


def print_report(results: list[dict], usage: dict) -> None:
    """Print a score line per exam, then the token counts and cost."""
    for exam_id in dict.fromkeys(result["exam_id"] for result in results):
        group = [result for result in results if result["exam_id"] == exam_id]
        print(format_summary(exam_id, summarize(group)))
    errors = sum(1 for result in results if result["error"])
    print(f"errors: {errors}")
    print(f"tokens: input {usage['input_tokens']}, output {usage['output_tokens']}, "
          f"cache write {usage['cache_creation_input_tokens']}, cache read {usage['cache_read_input_tokens']}")
    cost = cost_usd(usage)
    print("cost: prices not set in app/exam_check.py, so cost is not computed" if cost is None
          else f"cost: ${cost:.4f}")


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser for the exam check."""
    parser = argparse.ArgumentParser(description="Score the ISTQB sample exams with Claude.")
    parser.add_argument("--exam", help="one exam only, e.g. ctfl-exam-a")
    parser.add_argument("--limit", type=int, help="the first N questions of each exam")
    return parser


def main(argv: list[str] | None = None, client=None, exams_path: Path = EXAMS_PATH,
         results_path: Path = RESULTS_PATH, chunks_path: Path = CHUNKS_PATH) -> int:
    """Run the exam check and print the scores. Return an exit code."""
    args = build_parser().parse_args(argv)
    if args.limit is not None and args.limit < 1:
        print("error: --limit must be 1 or more", file=sys.stderr)
        return 1
    try:
        if not exams_path.exists():
            raise AnswerError(f"{exams_path.name} not found. Run: uv run python -m app.exams")
        rows = select_questions(load_questions(exams_path), args.exam, args.limit)
        if not rows:
            raise AnswerError("no questions to check for that exam. Run: uv run python -m app.exams")
        if client is None:
            client = make_client()
        usage = new_usage()
        results = run(rows, client, usage, chunks_path)
    except (SearchError, AnswerError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    write_results(results, results_path)
    print_report(results, usage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
