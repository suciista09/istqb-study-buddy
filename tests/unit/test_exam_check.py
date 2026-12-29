"""Unit tests for app/exam_check.py. A fake client stands in for the Anthropic API."""

import json
from types import SimpleNamespace

import anthropic
import pytest

from app import exam_check
from app.answer import MODEL
from app.exam_check import (
    PASS_PERCENT,
    build_request,
    check_question,
    cost_usd,
    main,
    new_usage,
    score,
    select_questions,
    summarize,
)

CHUNKS = [
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "1.4.3", "title": "Test oracles",
     "page": 22, "text": "A test oracle is a source of information for determining the expected result."},
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2", "title": "Black-box techniques",
     "page": 40, "text": "Black-box techniques derive tests from the specification."},
    {"cert": "CT-AI", "syllabus_version": "2.0", "section": "2.1", "title": "AI oracles",
     "page": 10, "text": "An oracle for an AI system may be hard to define."},
]

ROW = {"exam_id": "demo-exam", "cert": "CTFL", "number": 1,
       "question": "What is a test oracle?",
       "options": {"a": "A tester", "b": "A source of expected results", "c": "A defect", "d": "A tool"},
       "pick": 1, "correct": ["b"]}
TWO_ROW = {**ROW, "number": 2, "pick": 2, "correct": ["a", "d"]}


class FakeClient:
    """Stands in for anthropic.Anthropic. Returns the reply for each call, in order, or raises."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        """Record the request and return the next scripted response."""
        self.requests.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if reply is None:
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="I am not sure")],
                                   usage=SimpleNamespace(input_tokens=5, output_tokens=2))
        block = SimpleNamespace(type="tool_use", name="record_choice", input=reply)
        usage = SimpleNamespace(input_tokens=100, output_tokens=10, cache_read_input_tokens=50,
                                cache_creation_input_tokens=0)
        return SimpleNamespace(content=[block], usage=usage)


@pytest.fixture
def chunks_file(tmp_path):
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in CHUNKS) + "\n", encoding="utf-8")
    return path


def test_request_uses_haiku_cached_instructions_and_forced_tool(chunks_file):
    client = FakeClient([{"picked": ["b"], "cited_sections": [1]}])
    check_question(client, ROW, new_usage(), chunks_file)
    request = client.requests[0]
    assert request["model"] == MODEL == "claude-haiku-5-5"
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert request["tool_choice"] == {"type": "tool", "name": "record_choice"}
    assert request["max_tokens"] == 1024


def test_only_top_five_sections_of_the_question_cert_are_sent(tmp_path):
    many = [{"cert": "CTFL", "syllabus_version": "4.0.1", "section": f"3.{n}", "title": f"Topic {n}",
             "page": n, "text": "oracle " * (n + 1)} for n in range(1, 9)]
    many.append({**CHUNKS[2]})
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in many) + "\n", encoding="utf-8")
    client = FakeClient([{"picked": ["b"], "cited_sections": [1]}])
    check_question(client, ROW, new_usage(), path)
    text = client.requests[0]["messages"][0]["content"]
    assert text.count("[") >= 1
    assert "CT-AI" not in text
    assert "[6] CTFL" not in text


def test_right_only_when_letters_equal_the_key(chunks_file):
    client = FakeClient([{"picked": ["b"], "cited_sections": [1]}])
    result = check_question(client, ROW, new_usage(), chunks_file)
    assert result["right"] is True
    assert result["picked"] == ["b"] and result["correct"] == ["b"]
    assert result["cited_sections"] == [{"cert": "CTFL", "section": "1.4.3"}]
    assert result["error"] is None


def test_wrong_letter_is_wrong(chunks_file):
    client = FakeClient([{"picked": ["a"], "cited_sections": []}])
    assert check_question(client, ROW, new_usage(), chunks_file)["right"] is False


def test_partial_pick_on_select_two_is_wrong():
    assert score(["a"], ["a", "d"]) is False
    assert score(["d", "a"], ["a", "d"]) is True


def test_invented_section_numbers_are_dropped(chunks_file):
    client = FakeClient([{"picked": ["b"], "cited_sections": [99, 0, "1", 1, 2]}])
    result = check_question(client, ROW, new_usage(), chunks_file)
    assert result["cited_sections"] == [{"cert": "CTFL", "section": "1.4.3"}]


def test_no_tool_call_counts_as_wrong_with_error_and_run_continues(chunks_file):
    client = FakeClient([None, {"picked": ["b"], "cited_sections": []}])
    rows = select_questions([ROW, {**ROW, "number": 2}], None, None)
    results = [check_question(client, row, new_usage(), chunks_file) for row in rows]
    assert results[0]["error"] == "no tool call"
    assert results[0]["right"] is False
    assert results[1]["right"] is True


def test_api_error_is_marked_and_run_continues(chunks_file):
    error = anthropic.APIConnectionError(request=SimpleNamespace())
    client = FakeClient([error, {"picked": ["b"], "cited_sections": []}])
    first = check_question(client, ROW, new_usage(), chunks_file)
    second = check_question(client, ROW, new_usage(), chunks_file)
    assert first["error"].startswith("API call failed")
    assert first["right"] is False
    assert second["right"] is True


def test_usage_is_added_up_from_each_response(chunks_file):
    usage = new_usage()
    client = FakeClient([{"picked": ["b"], "cited_sections": []}, {"picked": ["b"], "cited_sections": []}])
    check_question(client, ROW, usage, chunks_file)
    check_question(client, ROW, usage, chunks_file)
    assert usage["input_tokens"] == 200
    assert usage["output_tokens"] == 20
    assert usage["cache_read_input_tokens"] == 100


def test_summary_passes_at_65_percent_and_fails_below():
    passing = [{"right": True}] * 13 + [{"right": False}] * 7
    failing = [{"right": True}] * 12 + [{"right": False}] * 8
    assert PASS_PERCENT == 65
    assert summarize(passing) == {"total": 20, "right": 13, "percent": 65.0, "passed": True}
    assert summarize(failing)["passed"] is False


def test_summary_pass_check_uses_exact_score_not_rounded_percent():
    just_under = [{"right": True}] * 1299 + [{"right": False}] * 701
    assert summarize(just_under)["passed"] is False
    assert summarize([{"right": True}] * 1300 + [{"right": False}] * 700)["passed"] is True


def test_printed_percent_is_cut_not_rounded_up_to_a_pass():
    just_under = [{"right": True}] * 1299 + [{"right": False}] * 701
    assert summarize(just_under)["percent"] == 64.9
    assert summarize(just_under)["passed"] is False


def test_empty_summary_does_not_pass():
    assert summarize([])["passed"] is False


def test_select_questions_limits_each_exam_and_filters_by_exam():
    rows = [{**ROW, "exam_id": "a", "number": n} for n in range(1, 4)]
    rows += [{**ROW, "exam_id": "b", "number": n} for n in range(1, 4)]
    assert len(select_questions(rows, None, 2)) == 4
    assert [r["number"] for r in select_questions(rows, "b", None)] == [1, 2, 3]


def test_cost_is_not_computed_until_prices_are_set(monkeypatch):
    monkeypatch.setattr(exam_check, "PRICE_PER_MTOK", None)
    assert cost_usd(new_usage()) is None


def test_cost_uses_per_million_prices(monkeypatch):
    prices = {"input": 1.0, "output": 2.0, "cache_write": 3.0, "cache_read": 0.5}
    monkeypatch.setattr(exam_check, "PRICE_PER_MTOK", prices)
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000,
             "cache_creation_input_tokens": 0, "cache_read_input_tokens": 2_000_000}
    assert cost_usd(usage) == pytest.approx(1.0 + 2.0 + 1.0)


def test_main_writes_results_without_question_text(tmp_path, chunks_file, capsys):
    exams = tmp_path / "exams.jsonl"
    exams.write_text(json.dumps(ROW) + "\n" + json.dumps(TWO_ROW) + "\n", encoding="utf-8")
    results = tmp_path / "results" / "exam_check.jsonl"
    client = FakeClient([{"picked": ["b"], "cited_sections": [1]}, {"picked": ["a"], "cited_sections": []}])
    code = main(["--exam", "demo-exam"], client=client, exams_path=exams,
                results_path=results, chunks_path=chunks_file)
    assert code == 0
    lines = [json.loads(line) for line in results.read_text(encoding="utf-8").splitlines()]
    assert [line["right"] for line in lines] == [True, False]
    assert set(lines[0]) == {"exam_id", "number", "picked", "correct", "right", "cited_sections", "error"}
    assert "What is a test oracle" not in results.read_text(encoding="utf-8")
    printed = capsys.readouterr().out
    assert "demo-exam: 1/2 right, 50.0% FAIL" in printed
    assert "cost: $" in printed


def test_main_reports_missing_exams_file(tmp_path, capsys):
    code = main([], client=FakeClient([]), exams_path=tmp_path / "missing.jsonl")
    assert code == 1
    assert "app.exams" in capsys.readouterr().err


def test_build_request_asks_for_two_when_pick_is_two():
    request = build_request(TWO_ROW, [])
    assert "Select TWO." in request["messages"][0]["content"]


@pytest.mark.paid
def test_three_real_ctfl_exam_a_questions_run_end_to_end(tmp_path):
    """Calls the real API on 3 questions from CTFL exam A. Needs exams.jsonl and the chunks."""
    from app.answer import make_client
    from app.exam_check import EXAMS_PATH, load_questions
    from app.search import CHUNKS_PATH

    if not (EXAMS_PATH.exists() and CHUNKS_PATH.exists()):
        pytest.skip("needs data/processed/exams.jsonl and chunks.jsonl")
    rows = select_questions(load_questions(), "ctfl-exam-a", 3)
    usage = new_usage()
    results = [check_question(make_client(), row, usage) for row in rows]
    assert len(results) == 3
    assert all(result["error"] is None or isinstance(result["error"], str) for result in results)
    assert usage["input_tokens"] > 0
