"""Unit tests for app/exams.py. The exam text here is made up, not ISTQB text."""

import json

import pytest

from app.exams import (
    MIN_QUESTIONS,
    ParseError,
    answers_id,
    build_exam,
    parse_question,
    read_answer_key,
    run,
    split_questions,
)

QUESTION_PAGE = [
    "Certified Tester, Foundation Level\nSample Exams set A\nSample Exam – Questions",
    "Version 9.9 Page 8 of 31 Release January 1, 2030\n© Example Board",
    "Questions",
    "Question #1 (1 Point)",
    "Which statement describes a made-up widget?",
    "a) It is blue",
    "b) It is round and",
    "heavy",
    "c) It is loud",
    "d) It is wet",
    "Select ONE option.",
    "Question #2 (1 Point)",
    "Which TWO widgets are fake?",
    "a) Widget one",
    "b) Widget two",
    "c) Widget three",
    "Select TWO options.",
]

ANSWER_PAGE = [
    "Answer Key",
    "1 c FL-1.1.1 K1 1  2 a, c FL-1.2.1 K2 1",
    "Answers 1 c a) Is not correct because it is a made-up rationale.",
]


def test_split_questions_reads_each_block_and_drops_page_furniture():
    blocks, duplicates = split_questions(QUESTION_PAGE)
    assert duplicates == []
    assert set(blocks) == {"1", "2"}
    assert blocks["1"][0] == "Which statement describes a made-up widget?"
    assert all("Version" not in line and "©" not in line for line in blocks["1"])


def test_split_questions_ignores_contents_lines_and_additional_questions():
    pages = ["Table of Contents", "Question #1 ............ 8", "Question #A1 (1 Point)", "stem"]
    blocks, duplicates = split_questions(pages)
    assert blocks == {} and duplicates == []


def test_split_questions_drops_a_number_that_appears_twice():
    pages = ["Question #1 (1 Point)\nStem one\na) x\nb) y\nSelect ONE option.",
             "Question #1 (1 Point)\nStem again\na) x\nb) y\nSelect ONE option."]
    blocks, duplicates = split_questions(pages)
    assert duplicates == ["1"]
    assert "1" not in blocks


def test_parse_question_reads_stem_options_and_pick():
    lines = split_questions(QUESTION_PAGE)[0]["1"]
    parsed = parse_question(lines)
    assert parsed["pick"] == 1
    assert parsed["question"] == "Which statement describes a made-up widget?"
    assert parsed["options"] == {"a": "It is blue", "b": "It is round and heavy",
                                 "c": "It is loud", "d": "It is wet"}


def test_select_two_gives_pick_two():
    lines = split_questions(QUESTION_PAGE)[0]["2"]
    assert parse_question(lines)["pick"] == 2


def test_parse_question_rejects_missing_select_line():
    with pytest.raises(ParseError, match="Select"):
        parse_question(["Stem", "a) x", "b) y"])


def test_parse_question_rejects_options_out_of_order():
    with pytest.raises(ParseError, match="expected"):
        parse_question(["Stem", "a) x", "c) y", "Select ONE option."])


def test_parse_question_rejects_missing_stem():
    with pytest.raises(ParseError, match="question text"):
        parse_question(["a) x", "b) y", "Select ONE option."])


def test_read_answer_key_handles_two_columns_and_multiple_letters():
    key, conflicts = read_answer_key(ANSWER_PAGE)
    assert conflicts == []
    assert key == {"1": ["c"], "2": ["a", "c"]}


def test_read_answer_key_reports_conflicting_entries():
    key, conflicts = read_answer_key(["1 c FL-1.1.1 K1 1", "1 a FL-1.1.1 K1 1"])
    assert conflicts == ["1"]
    assert "1" not in key


def test_build_exam_keeps_matching_rows_and_warns_about_the_rest():
    question_pages = QUESTION_PAGE + ["Question #3 (1 Point)\nStem three\na) x\nb) y\nSelect ONE option."]
    answer_pages = ANSWER_PAGE + ["3 a FL-1.1.1 K1 1  4 b FL-1.1.1 K1 1"]
    rows, warnings = build_exam(question_pages, answer_pages, "demo-exam", "CTFL")
    numbers = [row["number"] for row in rows]
    assert numbers == [1, 2, 3]
    row = rows[0]
    assert row == {"exam_id": "demo-exam", "cert": "CTFL", "number": 1,
                   "question": "Which statement describes a made-up widget?",
                   "options": {"a": "It is blue", "b": "It is round and heavy",
                               "c": "It is loud", "d": "It is wet"},
                   "pick": 1, "correct": ["c"]}
    assert warnings == ["demo-exam question 4: not found in the questions file, skipped"]


def test_build_exam_skips_a_key_that_does_not_match_the_pick():
    pages = ["Question #1 (1 Point)\nStem\na) x\nb) y\nSelect ONE option."]
    rows, warnings = build_exam(pages, ["1 a, b FL-1.1.1 K1 1"], "demo-exam", "CTFL")
    assert rows == []
    assert "question 1: key has 2 letter(s) but the question asks for 1, skipped" in warnings[0]


def test_build_exam_skips_a_key_letter_that_is_not_an_option():
    pages = ["Question #1 (1 Point)\nStem\na) x\nb) y\nSelect ONE option."]
    rows, warnings = build_exam(pages, ["1 e FL-1.1.1 K1 1"], "demo-exam", "CTFL")
    assert rows == []
    assert "not options" in warnings[0]


def test_answers_id_matches_questions_entry():
    assert answers_id("ctfl-exam-a-questions") == "ctfl-exam-a-answers"


def make_pdf_entries(exam_id: str, cert: str) -> list[dict]:
    """Return sources entries for one exam, as data/sources.json lists them."""
    return [
        {"id": f"{exam_id}-questions", "cert": cert, "kind": "exam-questions", "version": "1", "url": "x"},
        {"id": f"{exam_id}-answers", "cert": cert, "kind": "exam-answers", "version": "1", "url": "x"},
    ]


def test_run_writes_jsonl_and_warns_when_fewer_than_35(tmp_path, capsys):
    raw = tmp_path / "raw"
    raw.mkdir()
    for name in ("demo-questions", "demo-answers"):
        (raw / f"{name}.pdf").write_bytes(b"%PDF")
    out = tmp_path / "exams.jsonl"

    def reader(path):
        return QUESTION_PAGE if "questions" in path.name else ANSWER_PAGE

    code = run(make_pdf_entries("demo", "CTFL"), raw, out, reader=reader)
    assert code == 0
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [row["number"] for row in rows] == [1, 2]
    printed = capsys.readouterr().out
    assert "demo: 2 questions" in printed
    assert f"warning: demo has 2 questions, fewer than {MIN_QUESTIONS}" in printed


def test_run_reports_missing_pdfs_with_exit_code_one(tmp_path, capsys):
    code = run(make_pdf_entries("demo", "CTFL"), tmp_path, tmp_path / "exams.jsonl")
    assert code == 1
    assert "missing PDF" in capsys.readouterr().out
