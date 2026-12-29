"""Make a practice quiz from random syllabus sections, then run it in the terminal.

Each question is written by Claude from one section only, with a tool call (the
same pattern as app/answer.py). The code then checks the question's format, checks
that the evidence quote is in the section, and asks the chooser from app/exam_check.py
to answer it from that section alone. A question must pass all three checks.
Grading is done by code.

Run with: uv run python -m app.quiz --cert CTFL [--chapter 4] [--count 5]
Needs ANTHROPIC_API_KEY and data/processed/chunks.jsonl (see app/search.py).
"""

import argparse
import random
import sys
from collections import Counter
from pathlib import Path

import anthropic

from app.answer import MODEL, AnswerError, format_citation, format_sections, make_client
from app.exam_check import add_usage, ask_claude, cost_usd, new_usage, score
from app.search import CHUNKS_PATH, SearchError, load_chunks, resolve_cert

MAX_TOKENS = 1024
ATTEMPTS_PER_QUESTION = 2
OPTION_COUNT = 4
LETTERS = ["a", "b", "c", "d"]
MIN_QUOTE_WORDS = 5
MAX_QUOTE_WORDS = 40
TOOL_NAME = "record_question"
INSTRUCTIONS = """You write multiple-choice practice questions for the ISTQB syllabi.
Use only the one numbered section the user gives you. Never use general knowledge.
Write one question with exactly four options and exactly one correct option.
Give a one or two sentence explanation of why the correct option is right.
Evidence is a quote of 5 to 40 words, copied word for word from the section, that supports the correct option.
Record the question with the record_question tool."""
TOOL = {
    "name": TOOL_NAME,
    "description": "Record one multiple-choice question, its correct letter, explanation and evidence quote.",
    "input_schema": {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"},
                        "minItems": OPTION_COUNT, "maxItems": OPTION_COUNT},
            "correct": {"type": "string", "enum": LETTERS},
            "explanation": {"type": "string"},
            "evidence": {"type": "string"},
        },
        "required": ["question", "options", "correct", "explanation", "evidence"],
    },
}


class QuizError(Exception):
    """A quiz the tool cannot make. The message tells the user what went wrong."""


def normalize(text: str) -> str:
    """Return the text with runs of spaces collapsed and case folded, for comparison."""
    return " ".join(text.split()).casefold()


def select_sections(chunks: list[dict], cert: str, chapter: int | None) -> list[dict]:
    """Return the sections of one syllabus, and of one chapter if chapter is given."""
    pool = [chunk for chunk in chunks if chunk["cert"] == cert]
    if chapter is not None:
        pool = [chunk for chunk in pool if chunk["section"].split(".")[0] == str(chapter)]
    return pool


def section_key(section: dict) -> tuple:
    """Return the identity of a section: its syllabus, version and section number."""
    return (section["cert"], section["syllabus_version"], section["section"])


def build_request(section: dict, made_before: list[str] | None = None) -> dict:
    """Return the Messages API arguments for one section. The cacheable instructions come first.

    made_before lists the questions already made from this section, so a reused section gets a different question.
    """
    prompt = f"Section:\n\n{format_sections([section])}\n\nWrite one question from this section only."
    if made_before:
        already = "\n".join(f"- {text}" for text in made_before)
        prompt += f"\n\nThese questions were already made from this section. Write a different question on a different fact:\n{already}"
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": INSTRUCTIONS, "cache_control": {"type": "ephemeral"}}],
        "tools": [TOOL],
        "tool_choice": {"type": "tool", "name": TOOL_NAME},
        "messages": [{"role": "user", "content": prompt}],
    }


def read_question(response) -> dict | None:
    """Return the tool input Claude recorded, or None if there is no tool call."""
    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == TOOL_NAME:
            return dict(block.input)
    return None


def well_formed(raw: dict) -> bool:
    """Return True if the question has 4 distinct non-empty options, a-d key, and non-empty text."""
    options = raw.get("options")
    if not isinstance(options, list) or len(options) != OPTION_COUNT:
        return False
    if not all(isinstance(option, str) and option.strip() for option in options):
        return False
    if len({normalize(option) for option in options}) != OPTION_COUNT:
        return False
    if raw.get("correct") not in LETTERS:
        return False
    texts = [raw.get("question"), raw.get("explanation")]
    return all(isinstance(text, str) and text.strip() for text in texts)


def quotes_section(raw: dict, section: dict) -> bool:
    """Return True if the evidence is 5 to 40 words and appears in the section text.

    Case and extra spaces are ignored.
    """
    evidence = raw.get("evidence")
    if not isinstance(evidence, str):
        return False
    words = len(evidence.split())
    if not MIN_QUOTE_WORDS <= words <= MAX_QUOTE_WORDS:
        return False
    return normalize(evidence) in normalize(section["text"])


def self_check(client, raw: dict, section: dict, usage: dict) -> bool:
    """Return True if the chooser picks the key letter from the section alone."""
    row = {
        "question": raw["question"],
        "options": dict(zip(LETTERS, raw["options"])),
        "pick": 1,
    }
    answer = ask_claude(client, row, [section], usage)
    return answer["error"] is None and score(answer["picked"], [raw["correct"]])


def make_question(client, section: dict, usage: dict,
                  made_before: list[str] | None = None) -> tuple[dict | None, str | None]:
    """Return (question, None) if it passes every check, else (None, reason).

    The reason is one of: "API error", "format", "evidence", "self-check".
    made_before lists the questions already made from this section.
    """
    try:
        response = client.messages.create(**build_request(section, made_before))
    except anthropic.APIError:
        return None, "API error"
    add_usage(usage, getattr(response, "usage", None))
    raw = read_question(response)
    if raw is None or not well_formed(raw):
        return None, "format"
    if not quotes_section(raw, section):
        return None, "evidence"
    if not self_check(client, raw, section, usage):
        return None, "self-check"
    question = {key: raw[key] for key in ("question", "options", "correct", "explanation", "evidence")}
    return {**question, "citation": format_citation(section)}, None


def attempt_order(pool: list[dict], count: int, chooser) -> list[dict]:
    """Return count x 2 sections to try.

    The pool is shuffled and used once, then shuffled and used again, so every section
    comes up once before any section is reused. An empty pool gives no attempts.
    """
    attempts = count * ATTEMPTS_PER_QUESTION
    if not pool:
        return []
    order: list[dict] = []
    while len(order) < attempts:
        batch = list(pool)
        chooser.shuffle(batch)
        order.extend(batch)
    return order[:attempts]


def generate_questions(client, pool: list[dict], count: int, usage: dict,
                       rng=None) -> tuple[list[dict], int, list[str]]:
    """Return (questions, attempts, rejection reasons) from random sections of the pool.

    Makes count x 2 attempts, one section each, and stops early at count questions.
    A reused section is sent with the questions already passed from it.
    """
    chooser = rng if rng is not None else random
    sections = attempt_order(pool, count, chooser)
    questions, rejects = [], []
    made: dict[tuple, list[str]] = {}
    for section in sections:
        if len(questions) == count:
            break
        key = section_key(section)
        question, reason = make_question(client, section, usage, made.get(key))
        if question is None:
            rejects.append(reason)
        else:
            questions.append(question)
            made.setdefault(key, []).append(question["question"])
    return questions, len(rejects) + len(questions), rejects


def format_rejects(attempts: int, rejects: list[str]) -> str:
    """Return the line that says how many attempts were rejected, and why."""
    line = f"rejected {len(rejects)} of {attempts} attempts"
    if rejects:
        line += ": " + ", ".join(f"{number} {reason}" for reason, number in Counter(rejects).items())
    return line


def ask_letter(question: dict, input_fn) -> str:
    """Show the options and return the letter typed. Ask again until it is a, b, c or d."""
    for letter, text in zip(LETTERS, question["options"]):
        print(f"  {letter}) {text}")
    while True:
        typed = input_fn("Your answer (a-d): ").strip().lower()
        if typed in LETTERS:
            return typed
        print("Please type a, b, c or d.")


def ask_one(number: int, total: int, question: dict, input_fn) -> bool:
    """Ask one question, print the right or wrong result with its evidence, and return True if right."""
    print(f"\nQuestion {number} of {total}\n{question['question']}")
    right = ask_letter(question, input_fn) == question["correct"]
    print("Right." if right else f"Wrong. The answer is {question['correct']}.")
    print(f"Explanation: {question['explanation']}")
    print(f'Evidence: "{question["evidence"]}"')
    print(f"Citation: {question['citation']}")
    return right


def run_quiz(questions: list[dict], input_fn) -> int:
    """Ask every question in order, print the score, and return the number right."""
    right = sum(ask_one(number, len(questions), question, input_fn)
                for number, question in enumerate(questions, start=1))
    print(f"\nScore: {right}/{len(questions)}")
    return right


def print_cost(usage: dict) -> None:
    """Print the total cost of the run from the token totals."""
    cost = cost_usd(usage)
    print("cost: prices not set in app/exam_check.py, so cost is not computed" if cost is None
          else f"cost: ${cost:.4f}")


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser for the quiz."""
    parser = argparse.ArgumentParser(description="Make and run an ISTQB practice quiz.")
    parser.add_argument("--cert", required=True, help="the syllabus: CTFL, CT-AI, CT-GenAI")
    parser.add_argument("--chapter", type=int, help="only sections of this chapter, e.g. 4")
    parser.add_argument("--count", type=int, default=5, help="number of questions (default 5)")
    return parser


def main(argv: list[str] | None = None, client=None, chunks_path: Path = CHUNKS_PATH,
         input_fn=input, rng=None) -> int:
    """Make the quiz, run it, print the score and cost. Return an exit code."""
    args = build_parser().parse_args(argv)
    if args.count < 1:
        print("error: --count must be 1 or more", file=sys.stderr)
        return 1
    usage = new_usage()
    try:
        cert = resolve_cert(args.cert)
        pool = select_sections(load_chunks(chunks_path), cert, args.chapter)
        if not pool:
            raise QuizError(f"no {cert} sections in chapter {args.chapter}. Try another chapter or leave out --chapter.")
        if client is None:
            client = make_client()
        questions, attempts, rejects = generate_questions(client, pool, args.count, usage, rng)
    except (SearchError, AnswerError, QuizError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(format_rejects(attempts, rejects))
    code = 0
    if not questions:
        print("error: no question passed the checks. Try again.", file=sys.stderr)
        code = 1
    else:
        try:
            run_quiz(questions, input_fn)
        except (EOFError, KeyboardInterrupt):
            print("\nquiz stopped early", file=sys.stderr)
            code = 1
    print_cost(usage)
    return code


if __name__ == "__main__":
    sys.exit(main())
