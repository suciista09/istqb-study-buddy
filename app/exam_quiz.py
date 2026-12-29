"""Practise on the real ISTQB sample exam questions from data/processed/exams.jsonl.

No Claude call is made. Questions are served in exam order, or in random order with
shuffle. A "Select TWO" question (pick 2) takes two different letters, in any order.
Grading is done by code, with the same score rule as app/exam_check.py.

Run with: uv run python -m app.quiz --exam ctfl-exam-a [--count 10] [--shuffle]
Needs data/processed/exams.jsonl (see app/exams.py).
"""

import re
from pathlib import Path

from app.exam_check import EXAMS_PATH, format_summary, load_questions, score, summarize

# Letters only, separated by spaces or commas: "a,c", "a c", "ac" or "c, a".
ANSWER_SHAPE = re.compile(r"[a-z](?:[\s,]*[a-z])*")


class ExamQuizError(Exception):
    """An exam quiz the tool cannot run. The message tells the user what went wrong."""


def load_exam_rows(path: Path = EXAMS_PATH) -> list[dict]:
    """Return every question row in exams.jsonl. Raise ExamQuizError if the file is missing."""
    if not path.exists():
        raise ExamQuizError(f"{path.name} not found. Run: uv run python -m app.exams")
    return load_questions(path)


def exam_rows(rows: list[dict], exam_id: str) -> list[dict]:
    """Return one exam's questions in exam order. Raise ExamQuizError, listing valid ids, if the id is unknown."""
    chosen = sorted((row for row in rows if row["exam_id"] == exam_id), key=lambda row: row["number"])
    if not chosen:
        valid = sorted({row["exam_id"] for row in rows})
        listed = ", ".join(valid) if valid else "none. Run: uv run python -m app.exams"
        raise ExamQuizError(f"unknown exam '{exam_id}'. Valid ids: {listed}")
    return chosen


def count_note(count: int | None, total: int) -> str | None:
    """Return a note when --count asks for more questions than the exam has, else None."""
    if count is None or count <= total:
        return None
    return f"This exam has {total} questions, so the quiz has all {total}."


def choose_questions(questions: list[dict], count: int | None, shuffle: bool, chooser) -> list[dict]:
    """Return the questions to serve. Shuffle first if asked, then keep the first count (all if None)."""
    order = list(questions)
    if shuffle:
        chooser.shuffle(order)
    return order if count is None else order[:count]


def parse_exam_answer(typed: str, question: dict) -> list[str] | None:
    """Return the letters typed, sorted, or None if the answer is not the right shape.

    The shape is right when there are exactly pick different letters, each one an option of the question.
    """
    text = typed.strip().lower()
    if not ANSWER_SHAPE.fullmatch(text):
        return None
    letters = [char for char in text if char.isalpha()]
    if len(letters) != question["pick"] or len(set(letters)) != len(letters):
        return None
    if any(letter not in question["options"] for letter in letters):
        return None
    return sorted(letters)


def answer_hint(question: dict) -> str:
    """Return the short hint shown when the typed answer is not the right shape."""
    choices = ", ".join(question["options"])
    if question["pick"] == 2:
        return f"Please type two different letters from {choices} (for example a,c)."
    return f"Please type one letter from {choices}."


def ask_exam_answer(question: dict, input_fn) -> list[str]:
    """Show the options and return the letters typed. Ask again until the shape is right."""
    for letter, text in question["options"].items():
        print(f"  {letter}) {text}")
    while True:
        letters = parse_exam_answer(input_fn("Your answer: "), question)
        if letters is not None:
            return letters
        print(answer_hint(question))


def ask_one_exam(number: int, total: int, question: dict, input_fn) -> bool:
    """Ask one question, print right or wrong with the official letter(s), and return True if right."""
    print(f"\nQuestion {number} of {total}\n{question['question']}")
    right = score(ask_exam_answer(question, input_fn), question["correct"])
    print("Right." if right else f"Wrong. The answer is {', '.join(question['correct'])}.")
    return right


def run_exam_quiz(questions: list[dict], input_fn) -> tuple[list[bool], bool]:
    """Ask the questions in order. Return (right or wrong for each one answered, finished).

    Stops at end of input or Ctrl-C. A question cut off part way is not counted.
    """
    outcomes: list[bool] = []
    try:
        for number, question in enumerate(questions, start=1):
            outcomes.append(ask_one_exam(number, len(questions), question, input_fn))
    except (EOFError, KeyboardInterrupt):
        return outcomes, False
    return outcomes, True


def score_line(exam_id: str, outcomes: list[bool], finished: bool) -> str:
    """Return the final score with PASS or FAIL, or the score so far if the quiz was stopped."""
    if finished:
        return format_summary(exam_id, summarize([{"right": right} for right in outcomes]))
    return f"Score so far: {sum(outcomes)}/{len(outcomes)} right"


def run_exam(exam_id: str, questions: list[dict], input_fn) -> int:
    """Run the exam quiz and print the score. Return 0 if finished, 1 if stopped early."""
    outcomes, finished = run_exam_quiz(questions, input_fn)
    if not finished:
        print("\nquiz stopped early")
    print(score_line(exam_id, outcomes, finished))
    return 0 if finished else 1
