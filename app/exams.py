"""Parse the ISTQB sample exams into data/processed/exams.jsonl.

Each exam has a questions PDF and an answers PDF, listed in data/sources.json as
<exam>-questions and <exam>-answers. Only the answer key table gives the correct
letters. A question is written only when its text, options and key all parse and
agree. Anything else is skipped and listed in a warning. The parser never guesses.

Run with: uv run python -m app.exams
Needs the PDFs first: uv run python -m app.download
"""

import json
import re
import sys
from pathlib import Path

from app.ingest import read_pdf_pages

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "data" / "sources.json"
RAW_DIR = ROOT / "data" / "raw"
OUT_PATH = ROOT / "data" / "processed" / "exams.jsonl"
MIN_QUESTIONS = 35

# "Question #12 (1 Point)" or "Question #A3 (1 Point)". Table-of-contents lines end
# in page numbers, so they do not match.
QUESTION_HEADER = re.compile(r"^Question #(A?\d+) \(\d+ Points?\)\s*$")
SELECT_LINE = re.compile(r"^Select (ONE|TWO) (?:option|answer)s?\.?\s*$")
OPTION_LINE = re.compile(r"^([a-e])\) (.*)$")
# Running headers and footers printed at the top of each page.
PAGE_FURNITURE = re.compile(
    r"^(Version .*Page \d+ of \d+|©|Certified Tester|AI Testing|Testing with Generative AI"
    r"|Sample Exams? set |Sample Exam –)"
)
# One answer key entry. The key table has two columns, so a line can hold two entries.
# Example: "1 c FL-1.1.1 K1 1  21 a FL-4.2.2 K3 1"
KEY_ENTRY = re.compile(r"(?<!\S)(A?\d{1,2}) ([a-e](?:, ?[a-e])*) ([A-Za-z]+-[\d.]+) K\d")
PICKS = {"ONE": 1, "TWO": 2}


class ParseError(Exception):
    """A question that cannot be read safely. The message says why."""


def question_number(line: str) -> str | None:
    """Return the number in a question header line, or None if the line is not a header."""
    match = QUESTION_HEADER.match(line.strip())
    return match.group(1) if match else None


def is_furniture(line: str) -> bool:
    """Return True for a running header or footer line that is not part of a question."""
    return bool(PAGE_FURNITURE.match(line.strip()))


def split_questions(pages: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """Return ({number: lines}, [duplicated numbers]) for the questions in the PDF text.

    Additional questions (numbers starting with A) are not part of the sample exam
    and are left out. A number that appears twice is reported as a duplicate.
    """
    blocks: dict[str, list[str]] = {}
    duplicates: list[str] = []
    current = None
    for line in "\n".join(pages).splitlines():
        number = question_number(line)
        if number is not None:
            current = None
            if number.startswith("A"):
                continue
            if number in blocks:
                duplicates.append(number)
            else:
                blocks[number] = []
                current = number
            continue
        if current is not None and line.strip() and not is_furniture(line):
            blocks[current].append(line.strip())
    for number in duplicates:
        blocks.pop(number, None)
    return blocks, duplicates


def find_options_start(lines: list[str]) -> int:
    """Return the index of the last 'a)' line, where the option list starts. Raise ParseError if none."""
    starts = [i for i, line in enumerate(lines) if line.startswith("a) ")]
    if not starts:
        raise ParseError("no option 'a)' found")
    return starts[-1]


def read_options(lines: list[str]) -> dict[str, str]:
    """Return {letter: text} for the option lines, in order a, b, c, ...

    A line that starts with the next letter begins a new option. Other lines
    continue the current option. Raise ParseError if the letters are out of order.
    """
    options: dict[str, str] = {}
    for line in lines:
        match = OPTION_LINE.match(line)
        if match:
            letter, text = match.groups()
            expected = chr(ord("a") + len(options))
            if letter != expected:
                raise ParseError(f"option '{letter})' found where '{expected})' was expected")
            options[letter] = text.strip()
        elif options:
            last = list(options)[-1]
            options[last] = f"{options[last]} {line}".strip()
        else:
            raise ParseError("text found before the first option")
    if len(options) < 2:
        raise ParseError("fewer than two options")
    return options


def parse_question(lines: list[str]) -> dict:
    """Return the question's stem, options and pick from its block of lines.

    The block must end with a 'Select ONE' or 'Select TWO' line. Raise ParseError
    if the stem, options or select line cannot be read.
    """
    select = next((i for i, line in enumerate(lines) if SELECT_LINE.match(line)), None)
    if select is None:
        raise ParseError("no 'Select ONE' or 'Select TWO' line")
    pick = PICKS[SELECT_LINE.match(lines[select]).group(1)]
    body = lines[:select]
    start = find_options_start(body)
    stem = " ".join(body[:start]).strip()
    if not stem:
        raise ParseError("no question text")
    return {"question": stem, "options": read_options(body[start:]), "pick": pick}


def read_answer_key(pages: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """Return ({number: sorted letters}, [numbers with conflicting keys]) from the key pages."""
    key: dict[str, list[str]] = {}
    conflicts: list[str] = []
    for match in KEY_ENTRY.finditer("\n".join(pages)):
        number, letters_text = match.group(1), match.group(2)
        if number.startswith("A"):
            continue
        letters = sorted(letter.strip() for letter in letters_text.split(","))
        if number in key and key[number] != letters:
            conflicts.append(number)
        key.setdefault(number, letters)
    for number in conflicts:
        key.pop(number, None)
    return key, conflicts


def check_correct(parsed: dict, letters: list[str]) -> None:
    """Raise ParseError unless the key letters match the pick and exist in the options."""
    if len(letters) != parsed["pick"]:
        raise ParseError(f"key has {len(letters)} letter(s) but the question asks for {parsed['pick']}")
    unknown = [letter for letter in letters if letter not in parsed["options"]]
    if unknown:
        raise ParseError(f"key letter(s) {', '.join(unknown)} are not options")


def build_exam(question_pages: list[str], answer_pages: list[str], exam_id: str,
               cert: str) -> tuple[list[dict], list[str]]:
    """Return (rows, warnings) for one exam. Each row is one question that parsed and matched its key."""
    blocks, duplicates = split_questions(question_pages)
    key, conflicts = read_answer_key(answer_pages)
    rows, warnings = [], []
    for number in duplicates:
        warnings.append(f"{exam_id} question {number}: appears twice in the questions file, skipped")
    for number in conflicts:
        warnings.append(f"{exam_id} question {number}: conflicting answer key, skipped")
    for number in sorted(set(blocks) | set(key), key=int):
        row, problem = parse_row(exam_id, cert, number, blocks.get(number), key.get(number))
        if problem:
            warnings.append(f"{exam_id} question {number}: {problem}, skipped")
        else:
            rows.append(row)
    return rows, warnings


def parse_row(exam_id: str, cert: str, number: str, lines, letters) -> tuple[dict | None, str | None]:
    """Return (row, None) for a question that parses, or (None, reason) if it does not."""
    if lines is None:
        return None, "not found in the questions file"
    if letters is None:
        return None, "no answer key entry"
    try:
        parsed = parse_question(lines)
        check_correct(parsed, letters)
    except ParseError as error:
        return None, str(error)
    row = {"exam_id": exam_id, "cert": cert, "number": int(number), "question": parsed["question"],
           "options": parsed["options"], "pick": parsed["pick"], "correct": letters}
    return row, None


def answers_id(questions_id: str) -> str:
    """Return the id of the answers entry that matches a questions entry, e.g. ctfl-exam-a-answers."""
    return questions_id[: -len("-questions")] + "-answers"


def exam_pairs(entries: list[dict]) -> list[tuple[dict, dict | None]]:
    """Return (questions entry, answers entry or None) for each exam, in sources order."""
    by_id = {entry["id"]: entry for entry in entries}
    return [(entry, by_id.get(answers_id(entry["id"])))
            for entry in entries if entry["kind"] == "exam-questions"]


def run(entries: list[dict], raw_dir: Path, out_path: Path, reader=read_pdf_pages) -> int:
    """Parse every exam and write exams.jsonl. Return an exit code."""
    rows: list[dict] = []
    missing = False
    for questions, answers in exam_pairs(entries):
        exam_id = questions["id"][: -len("-questions")]
        if answers is None:
            print(f"warning: {exam_id} has no answers entry in sources.json, skipped")
            missing = True
            continue
        q_pdf, a_pdf = raw_dir / f"{questions['id']}.pdf", raw_dir / f"{answers['id']}.pdf"
        if not (q_pdf.exists() and a_pdf.exists()):
            print(f"{exam_id}: missing PDF, run app.download first")
            missing = True
            continue
        found, warnings = build_exam(reader(q_pdf), reader(a_pdf), exam_id, questions["cert"])
        for warning in warnings:
            print(f"warning: {warning}")
        if len(found) < MIN_QUESTIONS:
            print(f"warning: {exam_id} has {len(found)} questions, fewer than {MIN_QUESTIONS}")
        print(f"{exam_id}: {len(found)} questions")
        rows.extend(found)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"wrote {len(rows)} questions to {out_path}")
    return 1 if missing else 0


def main() -> int:
    """Parse the sample exams listed in data/sources.json."""
    entries = json.loads(SOURCES.read_text(encoding="utf-8"))
    return run(entries, RAW_DIR, OUT_PATH)


if __name__ == "__main__":
    sys.exit(main())
