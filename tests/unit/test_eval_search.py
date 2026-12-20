import json

import pytest

from app.eval_search import evaluate, format_report, load_questions
from app.search import SearchError

CHUNKS = [
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2", "title": "Black-box test techniques",
     "page": 40, "text": "Black-box techniques derive tests from the specification."},
    {"cert": "CT-AI", "syllabus_version": "2.0", "section": "2.1", "title": "Test oracles",
     "page": 10, "text": "A test oracle is a source of information for the expected result."},
]


@pytest.fixture
def chunks_file(tmp_path):
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in CHUNKS) + "\n", encoding="utf-8")
    return path


def test_hit_when_expected_cert_and_section_are_in_top_k(chunks_file):
    questions = [{"question": "what is a test oracle", "cert": "CT-AI", "section": "2.1"}]
    totals, missed = evaluate(questions, path=chunks_file)
    assert totals["CT-AI"] == [1, 1]
    assert missed == []


def test_miss_is_listed_with_what_was_returned(chunks_file):
    questions = [{"question": "what is a test oracle", "cert": "CTFL", "section": "9.9"}]
    totals, missed = evaluate(questions, path=chunks_file)
    assert totals["CTFL"] == [0, 1]
    assert missed[0]["top"][0] == "CT-AI 2.1"


def test_same_section_number_in_another_cert_is_not_a_hit(chunks_file):
    questions = [{"question": "test oracle", "cert": "CTFL", "section": "2.1"}]
    _, missed = evaluate(questions, path=chunks_file)
    assert len(missed) == 1


def test_report_gives_per_cert_and_overall_recall(chunks_file):
    questions = [
        {"question": "what is a test oracle", "cert": "CT-AI", "section": "2.1"},
        {"question": "black-box techniques", "cert": "CTFL", "section": "9.9"},
    ]
    totals, missed = evaluate(questions, path=chunks_file)
    report = format_report(totals, missed)
    assert "recall@5 CT-AI: 1/1 = 100%" in report
    assert "recall@5 CTFL: 0/1 = 0%" in report
    assert "recall@5 overall: 1/2 = 50%" in report
    assert "black-box techniques" in report


def test_missing_question_file_is_an_error(tmp_path):
    with pytest.raises(SearchError, match="search_questions.jsonl"):
        load_questions(tmp_path / "search_questions.jsonl")
