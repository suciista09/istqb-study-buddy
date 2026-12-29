"""Acceptance tests for issue #14: the study buddy's features behind a local web API.

One test per acceptance criterion (1-8), named after it, plus edge cases the story implies.
Criterion 9 is about how the tests are built (TestClient, fake client, a paid /api/ask test),
so it is covered by tests/unit/test_web.py and not repeated here.
The data files are made up and written to a temporary folder. A fake Anthropic client
stands in for the API, so no test here calls the real API and no test costs money.
"""

import json
import random
from types import SimpleNamespace

import anthropic
import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from app import web
from app.exam_check import PRICE_PER_MTOK
from app.web import Paths, create_app

SECTION = {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "1.4.3", "title": "Test oracles",
           "page": 22, "text": "A test oracle is a source of information for determining the expected result."}
EVIDENCE = SECTION["text"]
EXPLANATION = "The oracle supplies the expected result."
COVERED = {"answer": "A test oracle is a source of expected results.", "cited_sections": [1], "covered": True}
QUESTION = {"question": "What does a test oracle provide?",
            "options": ["A test", "A source of expected results", "A defect", "A tool"],
            "correct": "b", "explanation": EXPLANATION, "evidence": EVIDENCE}
PICK_B = {"picked": ["b"], "cited_sections": [1]}
EXAM_ROWS = [
    {"exam_id": "ctfl-exam-a", "cert": "CTFL", "number": 1, "question": "Which is a test oracle?",
     "options": {"a": "A tool", "b": "A source of expected results", "c": "A defect", "d": "A plan"},
     "pick": 1, "correct": ["b"]},
    {"exam_id": "ctfl-exam-a", "cert": "CTFL", "number": 2, "question": "Pick two testing principles.",
     "options": {"a": "Testing shows presence of defects", "b": "Exhaustive testing is possible",
                 "c": "Early testing saves time", "d": "Tests never change"},
     "pick": 2, "correct": ["a", "c"]},
    {"exam_id": "ctfl-exam-a", "cert": "CTFL", "number": 3, "question": "What is a defect?",
     "options": {"a": "A flaw in code or a document", "b": "A reason for a test", "c": "A tester", "d": "A goal"},
     "pick": 1, "correct": ["a"]},
    {"exam_id": "ctfl-exam-b", "cert": "CTFL", "number": 1, "question": "Made-up question from exam b?",
     "options": {"a": "x", "b": "y", "c": "z", "d": "v"}, "pick": 1, "correct": ["c"]},
]
RESULT_ROWS = [
    {"exam_id": "ctfl-exam-a", "number": 1, "right": True},
    {"exam_id": "ctfl-exam-a", "number": 2, "right": True},
    {"exam_id": "ctfl-exam-a", "number": 3, "right": False},
    {"exam_id": "ctfl-exam-b", "number": 1, "right": False},
]


class FakeClaude:
    """Stands in for the Anthropic client. Returns scripted tool inputs keyed by tool name.

    An item that is an Exception is raised instead. Every request is recorded in requests.
    """

    def __init__(self, replies=None):
        self.replies = {name: list(items) for name, items in (replies or {}).items()}
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        """Return the next scripted reply for the tool the request asks for."""
        self.requests.append(kwargs)
        tool = kwargs["tools"][0]["name"]
        reply = self.replies[tool].pop(0)
        if isinstance(reply, Exception):
            raise reply
        usage = SimpleNamespace(input_tokens=100, output_tokens=10,
                                cache_read_input_tokens=0, cache_creation_input_tokens=0)
        block = SimpleNamespace(type="tool_use", name=tool, input=reply)
        return SimpleNamespace(content=[block], usage=usage)


def write_jsonl(path, rows):
    """Write rows as JSON lines at path and return the path."""
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


@pytest.fixture
def paths(tmp_path):
    """Made-up chunks, exams and saved exam check results, in a temporary folder."""
    return Paths(chunks=write_jsonl(tmp_path / "chunks.jsonl", [SECTION]),
                 exams=write_jsonl(tmp_path / "exams.jsonl", EXAM_ROWS),
                 results=write_jsonl(tmp_path / "exam_check.jsonl", RESULT_ROWS))


@pytest.fixture
def no_key(monkeypatch):
    """Make sure no real API key is seen, so a Claude call would fail with 503."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def api_for(paths, client=None):
    """Return a TestClient for the app with the fake client and a seeded random generator."""
    return TestClient(create_app(client=client, paths=paths, rng=random.Random(0)))


def cert_quiz_client(questions=1):
    """Return a fake client that writes the given number of valid cert questions and self-checks them."""
    return FakeClaude({"record_question": [QUESTION] * questions, "record_choice": [PICK_B] * (questions * 2)})


def start_cert(api, count=1, **extra):
    """POST a cert quiz start and return the response."""
    return api.post("/api/quiz/start", json={"mode": "cert", "cert": "CTFL", "count": count, **extra})


def start_exam(api, exam="ctfl-exam-a", **extra):
    """POST an exam quiz start and return the response."""
    return api.post("/api/quiz/start", json={"mode": "exam", "exam": exam, **extra})


def answer(api, quiz_id, number, letters):
    """POST one answer and return the response."""
    return api.post(f"/api/quiz/{quiz_id}/answer", json={"number": number, "letters": letters})


# Criterion 1: the server starts on 127.0.0.1 only, and /health says ok.

def test_criterion_1_server_starts_on_localhost_port_8000_only(monkeypatch):
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.append(kwargs))
    web.main()
    assert calls == [{"host": "127.0.0.1", "port": 8000}]


def test_criterion_1_health_returns_ok_true(paths):
    response = api_for(paths).get("/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


# Criterion 2: /api/ask returns answer(), with citations and covered.

def test_criterion_2_ask_returns_answer_citations_and_covered(paths):
    client = FakeClaude({"record_answer": [COVERED]})
    body = api_for(paths, client).post("/api/ask", json={"question": "what is a test oracle"}).json()
    assert body["answer"] == COVERED["answer"]
    assert body["covered"] is True
    assert body["citations"][0]["section"] == "1.4.3"
    assert body["citations"][0]["cert"] == "CTFL"


def test_criterion_2_ask_not_covered_says_so(paths):
    client = FakeClaude({"record_answer": [{"answer": "x", "cited_sections": [], "covered": False}]})
    body = api_for(paths, client).post("/api/ask", json={"question": "what is a test oracle"}).json()
    assert body["covered"] is False
    assert body["citations"] == []


def test_criterion_2_ask_accepts_a_cert(paths):
    client = FakeClaude({"record_answer": [COVERED]})
    response = api_for(paths, client).post("/api/ask", json={"question": "test oracle", "cert": "ctfl"})
    assert response.status_code == 200


# Criterion 3: quiz start builds questions and never sends answers, explanations or evidence.

def test_criterion_3_cert_quiz_start_returns_quiz_id_total_rejected_and_questions(paths):
    body = start_cert(api_for(paths, cert_quiz_client()), count=1, chapter=1).json()
    assert body["quiz_id"]
    assert body["total"] == 1
    assert body["rejected"] == 0
    question = body["questions"][0]
    assert question["number"] == 1
    assert question["text"] == QUESTION["question"]
    assert question["options"] == {"a": "A test", "b": "A source of expected results",
                                   "c": "A defect", "d": "A tool"}
    assert question["pick"] == 1


def test_criterion_3_cert_quiz_start_never_sends_answer_explanation_or_evidence(paths):
    response = start_cert(api_for(paths, cert_quiz_client()), count=1, chapter=1)
    assert EXPLANATION not in response.text
    assert EVIDENCE not in response.text
    for question in response.json()["questions"]:
        assert set(question) == {"number", "text", "options", "pick"}


def test_criterion_3_exam_quiz_start_never_sends_correct_letters(paths):
    body = start_exam(api_for(paths)).json()
    assert body["total"] == 3
    for question in body["questions"]:
        assert set(question) == {"number", "text", "options", "pick"}
        assert question["pick"] in (1, 2)
    assert [question["pick"] for question in body["questions"]] == [1, 2, 1]


def test_criterion_3_exam_quiz_respects_count_and_shuffle(paths):
    body = start_exam(api_for(paths), count=2, shuffle=True).json()
    assert body["total"] == 2
    assert sorted(question["number"] for question in body["questions"]) == [1, 2]


# Criterion 4: answering grades with score() and returns the result fields.

def test_criterion_4_right_answer_in_cert_mode_shows_explanation_evidence_and_citation(paths):
    api = api_for(paths, cert_quiz_client())
    quiz_id = start_cert(api, count=1, chapter=1).json()["quiz_id"]
    body = answer(api, quiz_id, 1, ["b"]).json()
    assert body["right"] is True
    assert body["correct"] == ["b"]
    assert body["explanation"] == EXPLANATION
    assert body["evidence"] == EVIDENCE
    assert body["citation"]


def test_criterion_4_wrong_answer_is_marked_wrong(paths):
    api = api_for(paths, cert_quiz_client())
    quiz_id = start_cert(api, count=1, chapter=1).json()["quiz_id"]
    assert answer(api, quiz_id, 1, ["a"]).json()["right"] is False


def test_criterion_4_exam_mode_hides_explanation_evidence_and_citation(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    body = answer(api, quiz_id, 1, ["b"]).json()
    assert body["right"] is True
    assert body["correct"] == ["b"]
    assert body["explanation"] is None
    assert body["evidence"] is None
    assert body["citation"] is None


def test_criterion_4_two_letter_question_needs_both_letters_right(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    assert answer(api, quiz_id, 2, ["a", "c"]).json()["right"] is True
    assert answer(api, quiz_id, 2, ["c", "a"]).json()["right"] is True


def test_criterion_4_two_letter_question_with_one_right_letter_is_wrong(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    assert answer(api, quiz_id, 2, ["a", "b"]).json()["right"] is False


# Criterion 5: unknown ids give 404, repeats do not change the score, and status is reported.

def test_criterion_5_unknown_quiz_id_returns_404(paths):
    api = api_for(paths)
    assert api.get("/api/quiz/no-such-quiz").status_code == 404
    response = answer(api, "no-such-quiz", 1, ["b"])
    assert response.status_code == 404
    assert "error" in response.json()


def test_criterion_5_unknown_question_number_returns_404(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    response = answer(api, quiz_id, 99, ["b"])
    assert response.status_code == 404
    assert "error" in response.json()


def test_criterion_5_repeat_answer_returns_first_result_and_keeps_score(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    first = answer(api, quiz_id, 1, ["b"]).json()
    again = answer(api, quiz_id, 1, ["a"]).json()
    assert again == first
    assert api.get(f"/api/quiz/{quiz_id}").json()["right"] == 1


def test_criterion_5_status_counts_answered_right_and_total(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    answer(api, quiz_id, 1, ["b"])
    answer(api, quiz_id, 2, ["a", "b"])
    body = api.get(f"/api/quiz/{quiz_id}").json()
    assert body["answered"] == 2
    assert body["right"] == 1
    assert body["total"] == 3


def test_criterion_5_exam_status_is_pass_at_65_percent(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    answer(api, quiz_id, 1, ["b"])
    answer(api, quiz_id, 2, ["a", "c"])
    assert api.get(f"/api/quiz/{quiz_id}").json()["verdict"] is None
    answer(api, quiz_id, 3, ["b"])
    assert api.get(f"/api/quiz/{quiz_id}").json()["verdict"] == "PASS"


def test_criterion_5_exam_status_is_fail_below_65_percent(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    answer(api, quiz_id, 1, ["a"])
    answer(api, quiz_id, 2, ["a", "c"])
    answer(api, quiz_id, 3, ["b"])
    assert api.get(f"/api/quiz/{quiz_id}").json()["verdict"] == "FAIL"


# Criterion 6: exam list and saved exam check summary, with no new check run.

def test_criterion_6_exams_lists_exam_ids_from_exams_jsonl(paths):
    assert api_for(paths).get("/api/exams").json() == {"exams": ["ctfl-exam-a", "ctfl-exam-b"]}


def test_criterion_6_exam_check_returns_summary_of_saved_results(paths):
    body = api_for(paths).get("/api/exam-check").json()
    by_id = {exam["exam_id"]: exam for exam in body["exams"]}
    assert by_id["ctfl-exam-a"]["total"] == 3
    assert by_id["ctfl-exam-a"]["right"] == 2
    assert by_id["ctfl-exam-a"]["passed"] is True
    assert by_id["ctfl-exam-b"]["passed"] is False


def test_criterion_6_exam_check_never_calls_claude(paths):
    client = FakeClaude()
    api_for(paths, client).get("/api/exam-check")
    assert client.requests == []


# Criterion 7: errors map to clear JSON.

def test_criterion_7_bad_cert_is_400_with_error(paths):
    response = api_for(paths).post("/api/ask", json={"question": "test oracle", "cert": "CTFL-X"})
    assert response.status_code == 400
    assert "error" in response.json()


def test_criterion_7_unknown_exam_is_400_with_error(paths):
    response = start_exam(api_for(paths), exam="ctfl-exam-zzz")
    assert response.status_code == 400
    assert "error" in response.json()


def test_criterion_7_unknown_chapter_is_400_with_error(paths):
    response = start_cert(api_for(paths, cert_quiz_client()), chapter=9)
    assert response.status_code == 400
    assert "error" in response.json()


def test_criterion_7_wrong_number_of_letters_is_400(paths):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    response = answer(api, quiz_id, 1, ["a", "b"])
    assert response.status_code == 400
    assert "error" in response.json()


def test_criterion_7_mode_cert_with_exam_id_is_400(paths):
    response = api_for(paths).post("/api/quiz/start",
                                   json={"mode": "cert", "cert": "CTFL", "exam": "ctfl-exam-a"})
    assert response.status_code == 400
    assert "error" in response.json()


def test_criterion_7_missing_chunks_is_409_with_command(paths, tmp_path):
    missing = Paths(chunks=tmp_path / "nothing" / "chunks.jsonl", exams=paths.exams, results=paths.results)
    response = api_for(missing, FakeClaude()).post("/api/ask", json={"question": "test oracle"})
    assert response.status_code == 409
    assert "app.ingest" in response.json()["error"]


def test_criterion_7_missing_exams_is_409_with_command(paths, tmp_path):
    missing = Paths(chunks=paths.chunks, exams=tmp_path / "nothing" / "exams.jsonl", results=paths.results)
    response = start_exam(api_for(missing))
    assert response.status_code == 409
    assert "app.exams" in response.json()["error"]


def test_criterion_7_missing_results_is_409_with_command(paths, tmp_path):
    missing = Paths(chunks=paths.chunks, exams=paths.exams, results=tmp_path / "nothing" / "exam_check.jsonl")
    response = api_for(missing).get("/api/exam-check")
    assert response.status_code == 409
    assert "app.exam_check" in response.json()["error"]


def test_criterion_7_claude_api_failure_is_502(paths):
    error = anthropic.APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
    client = FakeClaude({"record_answer": [error]})
    response = api_for(paths, client).post("/api/ask", json={"question": "test oracle"})
    assert response.status_code == 502
    assert "error" in response.json()


def test_criterion_7_missing_key_is_503_for_ask(paths, no_key):
    response = api_for(paths).post("/api/ask", json={"question": "test oracle"})
    assert response.status_code == 503
    assert "error" in response.json()


def test_criterion_7_missing_key_is_503_for_cert_quiz(paths, no_key):
    response = start_cert(api_for(paths), chapter=1)
    assert response.status_code == 503
    assert "error" in response.json()


def test_criterion_7_exam_mode_and_exam_check_work_without_key(paths, no_key):
    api = api_for(paths)
    quiz_id = start_exam(api).json()["quiz_id"]
    assert answer(api, quiz_id, 1, ["b"]).status_code == 200
    assert api.get("/api/exam-check").status_code == 200


# Criterion 8: every response that used Claude includes cost_usd from response.usage.

def test_criterion_8_ask_includes_cost_usd_from_usage(paths):
    client = FakeClaude({"record_answer": [COVERED]})
    body = api_for(paths, client).post("/api/ask", json={"question": "test oracle"}).json()
    expected = 100 * PRICE_PER_MTOK["input"] / 1_000_000 + 10 * PRICE_PER_MTOK["output"] / 1_000_000
    assert body["cost_usd"] == pytest.approx(expected)


def test_criterion_8_cert_quiz_start_includes_cost_usd(paths):
    body = start_cert(api_for(paths, cert_quiz_client()), chapter=1).json()
    assert isinstance(body["cost_usd"], float)
    assert body["cost_usd"] > 0


# Edge cases the story implies.

def test_edge_empty_question_is_400(paths):
    response = api_for(paths, FakeClaude()).post("/api/ask", json={"question": "   "})
    assert response.status_code == 400
    assert "error" in response.json()


def test_edge_question_with_no_matching_sections_makes_no_claude_call(paths):
    client = FakeClaude()
    body = api_for(paths, client).post("/api/ask", json={"question": "how do I bake bread"}).json()
    assert body["covered"] is False
    assert client.requests == []


def test_edge_zero_count_is_400(paths):
    response = start_exam(api_for(paths), count=0)
    assert response.status_code == 400
    assert "error" in response.json()


def test_edge_shuffle_in_cert_mode_is_400(paths):
    response = start_cert(api_for(paths, cert_quiz_client()), chapter=1, shuffle=True)
    assert response.status_code == 400
    assert "error" in response.json()


def test_edge_exam_mode_with_chapter_is_400(paths):
    response = start_exam(api_for(paths), chapter=1)
    assert response.status_code == 400
    assert "error" in response.json()


def test_edge_quizzes_are_separate_and_kept_in_memory(paths):
    api = api_for(paths)
    first = start_exam(api).json()["quiz_id"]
    second = start_exam(api).json()["quiz_id"]
    assert first != second
    answer(api, first, 1, ["b"])
    assert api.get(f"/api/quiz/{second}").json()["answered"] == 0
