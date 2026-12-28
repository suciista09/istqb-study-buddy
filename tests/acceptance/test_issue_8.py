"""Acceptance tests for issue #8: parse the sample exams and score them with Claude.

One test per acceptance criterion, plus edge cases. The parser tests use made-up exam
text in both PDF layouts (questions file and answer key file). The scoring tests use a
fake Claude client and fake syllabus chunks in a temporary folder, so no API call is made.
The paid test asks 3 real CTFL exam A questions and needs data/processed/ from the real PDFs.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.answer import MODEL
from app.exam_check import TOOL_NAME, format_summary, main as check_main, score, summarize
from app.exams import build_exam, run as run_exams
from app.exams import MIN_QUESTIONS

EXAM_ID = "ctfl-exam-a"
PAID_EXAMS_PATH = Path(__file__).resolve().parents[2] / "data" / "processed" / "exams.jsonl"

STEMS = {
    1: "Which technique derives tests from the specification?",
    2: "Which two items are test oracles?",
    3: "What is a test basis?",
}
OPTIONS = {
    1: {"a": "Black-box testing", "b": "Static analysis", "c": "Code coverage"},
    2: {"a": "A requirement", "b": "A specification", "c": "A defect log", "d": "An expected result"},
    3: {"a": "The input to test design", "b": "The output of test design", "c": "A defect"},
}
KEY = {1: "c", 2: "b, d", 3: "a"}

FAKE_CHUNKS = [
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": f"1.{n}", "title": f"Oracle topic {n}",
     "page": n, "text": f"A test oracle gives the expected result, topic {n}."}
    for n in range(1, 8)
]


# --- Helpers that build made-up exam text in the layout the parser reads

def question_text(number: int, stem: str, options: dict, pick: int = 1) -> str:
    """Return one question block as the questions PDF prints it."""
    lines = [f"Question #{number} (1 Point)", stem]
    lines += [f"{letter}) {text}" for letter, text in options.items()]
    lines.append("Select ONE option." if pick == 1 else "Select TWO options.")
    return "\n".join(lines)


def key_text(entries: list[tuple[int, str]]) -> str:
    """Return answer key lines, two entries per line as the two-column key table prints them."""
    lines = []
    for i in range(0, len(entries), 2):
        pair = entries[i:i + 2]
        lines.append("  ".join(f"{n} {letters} FL-1.1.{n} K1 1" for n, letters in pair))
    return "\n".join(lines)


def sample_pages() -> tuple[list[str], list[str]]:
    """Return (question pages, answer pages) for the three-question sample."""
    questions = "\n".join(
        question_text(n, STEMS[n], OPTIONS[n], pick=2 if n == 2 else 1) for n in (1, 2, 3))
    return [questions], [key_text([(n, KEY[n]) for n in (1, 2, 3)])]


def make_question_row(number: int, exam_id: str = EXAM_ID, cert: str = "CTFL") -> dict:
    """Return one exams.jsonl row, as app/exams.py writes it, for scoring tests."""
    pick = 2 if number == 2 else 1
    return {"exam_id": exam_id, "cert": cert, "number": number, "question": STEMS.get(number, "Q?"),
            "options": OPTIONS.get(number, {"a": "x", "b": "y"}), "pick": pick,
            "correct": ["b", "d"] if pick == 2 else (["c"] if number == 1 else ["a"])}


def write_exams(path: Path, rows: list[dict]) -> Path:
    """Write rows as exams.jsonl and return the path."""
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def write_chunks(path: Path) -> Path:
    """Write the fake syllabus chunks as chunks.jsonl and return the path."""
    path.write_text("\n".join(json.dumps(c) for c in FAKE_CHUNKS) + "\n", encoding="utf-8")
    return path


def tool_reply(picked: list[str], cited: list[int] | None = None) -> SimpleNamespace:
    """Return a fake response with one record_choice tool call and token usage."""
    block = SimpleNamespace(type="tool_use", name=TOOL_NAME,
                            input={"picked": picked, "cited_sections": cited or [1]})
    usage = SimpleNamespace(input_tokens=100, output_tokens=5,
                            cache_creation_input_tokens=0, cache_read_input_tokens=0)
    return SimpleNamespace(content=[block], usage=usage)


class FakeClient:
    """Stands in for anthropic.Anthropic. Records requests and answers with a reply per call."""

    def __init__(self, replies):
        self.replies = replies
        self.requests = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        """Record the request and return the next reply, which may be a callable of the request."""
        self.requests.append(kwargs)
        reply = self.replies(kwargs) if callable(self.replies) else self.replies[len(self.requests) - 1]
        return reply


def always(picked: list[str]):
    """Return a reply function that always picks the given letters."""
    return lambda request: tool_reply(picked)


# --- Criterion 1: app.exams writes one row per question with the exact fields

def test_criterion_1_exams_jsonl_has_one_row_per_question_with_exact_fields(tmp_path):
    questions, answers = sample_pages()
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / f"{EXAM_ID}-questions.pdf").touch()
    (raw / f"{EXAM_ID}-answers.pdf").touch()
    entries = [{"id": f"{EXAM_ID}-questions", "cert": "CTFL", "kind": "exam-questions"},
               {"id": f"{EXAM_ID}-answers", "cert": "CTFL", "kind": "exam-answers"}]
    pages = {f"{EXAM_ID}-questions.pdf": questions, f"{EXAM_ID}-answers.pdf": answers}
    out = tmp_path / "processed" / "exams.jsonl"

    code = run_exams(entries, raw, out, reader=lambda path: pages[path.name])

    assert code == 0
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert set(rows[0]) == {"exam_id", "cert", "number", "question", "options", "pick", "correct"}
    first = rows[0]
    assert first == {"exam_id": EXAM_ID, "cert": "CTFL", "number": 1, "question": STEMS[1],
                     "options": OPTIONS[1], "pick": 1, "correct": ["c"]}


# --- Criterion 2: a Select TWO question has pick 2 and both letters in correct

def test_criterion_2_select_two_has_pick_two_and_both_letters(tmp_path):
    questions, answers = sample_pages()

    rows, warnings = build_exam(questions, answers, EXAM_ID, "CTFL")

    two = next(row for row in rows if row["number"] == 2)
    assert two["pick"] == 2
    assert two["correct"] == ["b", "d"]
    assert warnings == []


# --- Criterion 3: unparseable questions are skipped with a warning naming exam and number;
# the parser never guesses a key

def test_criterion_3_unparseable_questions_are_skipped_with_warning(tmp_path):
    no_options = "\n".join(["Question #4 (1 Point)", "A stem with no options.", "Select ONE option."])
    bad_letter = question_text(5, "Pick the right letter?", {"a": "one", "b": "two", "c": "three"})
    questions = "\n".join([question_text(1, STEMS[1], OPTIONS[1]), no_options, bad_letter])
    answers = key_text([(1, "c"), (4, "a"), (5, "e"), (6, "a")])  # 6 has no question text

    rows, warnings = build_exam([questions], [answers], EXAM_ID, "CTFL")

    assert [row["number"] for row in rows] == [1]
    assert any(w.startswith(f"{EXAM_ID} question 4:") for w in warnings)
    assert any(w.startswith(f"{EXAM_ID} question 5:") for w in warnings)
    assert any(w.startswith(f"{EXAM_ID} question 6:") for w in warnings)
    assert all(w.endswith("skipped") for w in warnings)


def test_criterion_3_key_that_disagrees_with_select_line_is_not_guessed(tmp_path):
    questions = question_text(1, STEMS[1], OPTIONS[1], pick=1)  # Select ONE
    answers = key_text([(1, "a, b")])  # key claims two letters

    rows, warnings = build_exam([questions], [answers], EXAM_ID, "CTFL")

    assert rows == []
    assert any("question 1" in w for w in warnings)


# --- Criterion 4: the run prints the count per exam and warns below 35 questions

def test_criterion_4_prints_count_and_warns_below_35(tmp_path, capsys):
    small_q, small_a = sample_pages()
    big_numbers = range(1, MIN_QUESTIONS + 1)
    big_q = "\n".join(question_text(n, f"Stem {n}?", {"a": "x", "b": "y"}) for n in big_numbers)
    big_a = key_text([(n, "a") for n in big_numbers])
    raw = tmp_path / "raw"
    raw.mkdir()
    entries, pages = [], {}
    for exam, qpages, apages in (("ctfl-exam-a", small_q, small_a), ("ctfl-exam-b", [big_q], [big_a])):
        for kind, text in (("questions", qpages), ("answers", apages)):
            (raw / f"{exam}-{kind}.pdf").touch()
            pages[f"{exam}-{kind}.pdf"] = text
        entries += [{"id": f"{exam}-questions", "cert": "CTFL", "kind": "exam-questions"},
                    {"id": f"{exam}-answers", "cert": "CTFL", "kind": "exam-answers"}]

    run_exams(entries, raw, tmp_path / "exams.jsonl", reader=lambda path: pages[path.name])

    out = capsys.readouterr().out
    assert "ctfl-exam-a: 3 questions" in out
    assert f"ctfl-exam-b: {MIN_QUESTIONS} questions" in out
    assert f"ctfl-exam-a has 3 questions, fewer than {MIN_QUESTIONS}" in out
    assert "ctfl-exam-b has" not in out


# --- Criterion 5: exam_check answers each question with the top 5 sections and a tool call

def test_criterion_5_each_question_gets_top_five_sections_and_a_tool_call(tmp_path, capsys):
    exams = write_exams(tmp_path / "exams.jsonl", [make_question_row(n) for n in (1, 2, 3)]
                        + [make_question_row(1, exam_id="ctai-exam", cert="CT-AI")])
    client = FakeClient(always(["c"]))

    code = check_main(["--exam", EXAM_ID], client=client, exams_path=exams,
                      results_path=tmp_path / "r.jsonl", chunks_path=write_chunks(tmp_path / "c.jsonl"))

    assert code == 0
    assert len(client.requests) == 3
    for request in client.requests:
        assert request["model"] == MODEL == "claude-haiku-5-5"
        assert request["tools"][0]["name"] == TOOL_NAME
        assert request["tool_choice"] == {"type": "tool", "name": TOOL_NAME}
        sent = request["messages"][0]["content"]
        assert sum(1 for line in sent.splitlines() if line.startswith("[")) == 5


def test_criterion_5_limit_takes_first_n_questions_per_exam(tmp_path):
    exams = write_exams(tmp_path / "exams.jsonl", [make_question_row(n) for n in (1, 2, 3)])
    client = FakeClient(always(["a"]))

    check_main(["--exam", EXAM_ID, "--limit", "2"], client=client, exams_path=exams,
               results_path=tmp_path / "r.jsonl", chunks_path=write_chunks(tmp_path / "c.jsonl"))

    assert len(client.requests) == 2


# --- Criterion 6: right only on an exact match; results file and PASS at 65%

def test_criterion_6_right_only_when_letters_equal_key_exactly():
    assert score(["d", "b"], ["b", "d"]) is True
    assert score(["b"], ["b", "d"]) is False
    assert score(["a", "b"], ["b"]) is False
    assert score(["b", "b"], ["b", "d"]) is False


def test_criterion_6_results_file_has_required_fields_and_no_question_text(tmp_path):
    exams = write_exams(tmp_path / "exams.jsonl", [make_question_row(1), make_question_row(2)])
    client = FakeClient([tool_reply(["c"]), tool_reply(["b", "d"])])
    results = tmp_path / "r.jsonl"

    check_main(["--exam", EXAM_ID], client=client, exams_path=exams, results_path=results,
               chunks_path=write_chunks(tmp_path / "c.jsonl"))

    lines = results.read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert len(rows) == 2
    for row in rows:
        assert {"exam_id", "number", "picked", "correct", "right", "cited_sections"} <= set(row)
        assert "question" not in row
        assert all(set(s) == {"cert", "section"} for s in row["cited_sections"])
    assert rows[0]["right"] is True and rows[1]["right"] is True
    assert STEMS[1] not in results.read_text(encoding="utf-8")


def test_criterion_6_pass_at_65_percent_and_fail_below():
    at_65 = summarize([{"right": True}] * 13 + [{"right": False}] * 7)
    below = summarize([{"right": True}] * 12 + [{"right": False}] * 8)

    assert at_65["percent"] == 65.0 and at_65["passed"] is True
    assert below["percent"] == 60.0 and below["passed"] is False
    assert format_summary(EXAM_ID, at_65).endswith("65.0% PASS")
    assert format_summary(EXAM_ID, below).endswith("60.0% FAIL")


@pytest.mark.xfail(strict=True, reason="QA finding: summarize() rounds the percent to one decimal "
                   "before the PASS check, so 64.95% (1299 of 2000) prints 65.0% and passes.")
def test_criterion_6_just_under_65_percent_does_not_pass():
    result = summarize([{"right": True}] * 1299 + [{"right": False}] * 701)

    assert result["passed"] is False
    assert format_summary(EXAM_ID, result).endswith("FAIL")


# --- Criterion 7: no tool call counts as wrong, marked error, and the run continues

def test_criterion_7_no_tool_call_is_wrong_with_error_and_run_continues(tmp_path, capsys):
    exams = write_exams(tmp_path / "exams.jsonl", [make_question_row(1), make_question_row(3)])
    text_only = SimpleNamespace(content=[SimpleNamespace(type="text", text="I think it is c.")],
                                usage=SimpleNamespace(input_tokens=1, output_tokens=1,
                                                      cache_creation_input_tokens=0,
                                                      cache_read_input_tokens=0))
    client = FakeClient([text_only, tool_reply(["a"])])
    results = tmp_path / "r.jsonl"

    code = check_main(["--exam", EXAM_ID], client=client, exams_path=exams, results_path=results,
                      chunks_path=write_chunks(tmp_path / "c.jsonl"))

    rows = [json.loads(line) for line in results.read_text(encoding="utf-8").splitlines()]
    assert code == 0
    assert len(rows) == 2
    assert rows[0]["right"] is False and rows[0]["error"] == "no tool call"
    assert rows[1]["right"] is True and rows[1]["error"] is None
    assert "errors: 1" in capsys.readouterr().out


# --- Criterion 8: the run prints the total cost from response.usage

def test_criterion_8_prints_token_totals_summed_from_usage(tmp_path, capsys):
    exams = write_exams(tmp_path / "exams.jsonl", [make_question_row(1), make_question_row(3)])
    client = FakeClient(always(["c"]))

    check_main(["--exam", EXAM_ID], client=client, exams_path=exams,
               results_path=tmp_path / "r.jsonl", chunks_path=write_chunks(tmp_path / "c.jsonl"))

    out = capsys.readouterr().out
    assert "tokens: input 200, output 10" in out


@pytest.mark.xfail(strict=True, reason="QA finding: app/exam_check.py prints token counts and "
                   "'cost not computed' because PRICE_PER_MTOK is None; no dollar cost is printed.")
def test_criterion_8_prints_total_cost_in_dollars(tmp_path, capsys):
    exams = write_exams(tmp_path / "exams.jsonl", [make_question_row(1)])
    client = FakeClient(always(["c"]))

    check_main(["--exam", EXAM_ID], client=client, exams_path=exams,
               results_path=tmp_path / "r.jsonl", chunks_path=write_chunks(tmp_path / "c.jsonl"))

    assert "cost: $" in capsys.readouterr().out


# --- Criterion 9 (paid): 3 real CTFL exam A questions. Needs data/processed/exams.jsonl.

@pytest.mark.paid
def test_criterion_9_paid_three_real_ctfl_exam_a_questions(tmp_path):
    if not PAID_EXAMS_PATH.exists():
        pytest.skip("data/processed/exams.jsonl is missing; run app.download and app.exams first")
    results = tmp_path / "r.jsonl"

    code = check_main(["--exam", EXAM_ID, "--limit", "3"], exams_path=PAID_EXAMS_PATH, results_path=results)

    rows = [json.loads(line) for line in results.read_text(encoding="utf-8").splitlines()]
    assert code == 0
    assert len(rows) == 3
    assert all(row["exam_id"] == EXAM_ID and isinstance(row["right"], bool) for row in rows)


# --- Edge cases

def test_edge_missing_pdf_exits_with_error_and_writes_nothing(tmp_path, capsys):
    entries = [{"id": f"{EXAM_ID}-questions", "cert": "CTFL", "kind": "exam-questions"},
               {"id": f"{EXAM_ID}-answers", "cert": "CTFL", "kind": "exam-answers"}]
    out = tmp_path / "exams.jsonl"

    code = run_exams(entries, tmp_path / "empty", out, reader=lambda path: [])

    assert code == 1
    assert "missing PDF" in capsys.readouterr().out


def test_edge_missing_exams_file_exits_with_error(tmp_path, capsys):
    code = check_main([], client=FakeClient([]), exams_path=tmp_path / "nope.jsonl",
                      results_path=tmp_path / "r.jsonl", chunks_path=write_chunks(tmp_path / "c.jsonl"))

    assert code == 1
    assert "nope.jsonl not found" in capsys.readouterr().err


def test_edge_unknown_exam_exits_with_error(tmp_path, capsys):
    exams = write_exams(tmp_path / "exams.jsonl", [make_question_row(1)])

    code = check_main(["--exam", "ctfl-exam-z"], client=FakeClient([]), exams_path=exams,
                      results_path=tmp_path / "r.jsonl", chunks_path=write_chunks(tmp_path / "c.jsonl"))

    assert code == 1
    assert "no questions" in capsys.readouterr().err


def test_edge_empty_exams_file_exits_with_error(tmp_path, capsys):
    exams = write_exams(tmp_path / "exams.jsonl", [])

    code = check_main([], client=FakeClient([]), exams_path=exams,
                      results_path=tmp_path / "r.jsonl", chunks_path=write_chunks(tmp_path / "c.jsonl"))

    assert code == 1
    assert "no questions" in capsys.readouterr().err


def test_edge_zero_limit_is_rejected(tmp_path, capsys):
    exams = write_exams(tmp_path / "exams.jsonl", [make_question_row(1)])

    code = check_main(["--limit", "0"], client=FakeClient([]), exams_path=exams,
                      results_path=tmp_path / "r.jsonl", chunks_path=write_chunks(tmp_path / "c.jsonl"))

    assert code == 1
    assert "--limit must be 1 or more" in capsys.readouterr().err
