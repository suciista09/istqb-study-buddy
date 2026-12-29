import json
import random
from types import SimpleNamespace

import anthropic
import pytest
from fastapi.testclient import TestClient

from app.exam_check import PRICE_PER_MTOK
from app.web import HOST, Paths, create_app

CHUNKS = [
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "1.4.3", "title": "Test oracles",
     "page": 22, "text": "A test oracle is a source of information for determining the expected result."},
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2", "title": "Black-box test techniques",
     "page": 40, "text": "Black-box techniques derive tests from the specification, not the code."},
]
EVIDENCE = "A test oracle is a source of information for determining the expected result."
QUESTION = {"question": "What does a test oracle provide?",
            "options": ["A test", "A source of expected results", "A defect", "A tool"],
            "correct": "b", "explanation": "The oracle supplies the expected result.",
            "evidence": EVIDENCE}
PICK_B = {"picked": ["b"], "cited_sections": [1]}
PICK_A = {"picked": ["a"], "cited_sections": [1]}
COVERED = {"answer": "A test oracle is a source of expected results.", "cited_sections": [1], "covered": True}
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
]
RESULT_ROWS = [
    {"exam_id": "ctfl-exam-a", "number": 1, "right": True},
    {"exam_id": "ctfl-exam-a", "number": 2, "right": True},
    {"exam_id": "ctfl-exam-a", "number": 3, "right": False},
    {"exam_id": "ctfl-exam-b", "number": 1, "right": False},
]


class FakeClaude:
    """Stands in for anthropic.Anthropic. Returns scripted tool inputs, one list per tool name.

    An item is a dict (the tool input) or an Exception (raised). Every request is recorded.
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
        if reply is None:
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="no")], usage=usage)
        block = SimpleNamespace(type="tool_use", name=tool, input=reply)
        return SimpleNamespace(content=[block], usage=usage)


def write_jsonl(path, rows):
    """Write rows as JSON lines and return the path."""
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


@pytest.fixture
def paths(tmp_path):
    """Small made-up data files for the API."""
    return Paths(chunks=write_jsonl(tmp_path / "chunks.jsonl", CHUNKS),
                 exams=write_jsonl(tmp_path / "exams.jsonl", EXAM_ROWS),
                 results=write_jsonl(tmp_path / "exam_check.jsonl", RESULT_ROWS))


@pytest.fixture
def no_key(monkeypatch):
    """Make sure no real API key is seen, so a Claude call would fail with 503."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def make_api(paths, client=None, seed=0):
    """Return a TestClient for the app with the fake client and a seeded random generator."""
    return TestClient(create_app(client=client, paths=paths, rng=random.Random(seed)))


def cert_start(api, **extra):
    """POST a cert quiz start and return the response. Chapter 1 holds one section, so the order is fixed."""
    return api.post("/api/quiz/start", json={"mode": "cert", "cert": "CTFL", "count": 1, "chapter": 1, **extra})


def exam_start(api, **extra):
    """POST an exam quiz start and return the response."""
    return api.post("/api/quiz/start", json={"mode": "exam", "exam": "ctfl-exam-a", **extra})


def test_server_binds_to_localhost_only():
    assert HOST == "127.0.0.1"


def test_health_says_ok(paths):
    assert make_api(paths).get("/health").json() == {"ok": True}


def test_ask_returns_answer_citations_covered_and_cost(paths):
    client = FakeClaude({"record_answer": [COVERED]})
    response = make_api(paths, client).post("/api/ask", json={"question": "what is a test oracle"})
    body = response.json()
    assert response.status_code == 200
    assert body["covered"] is True
    assert body["answer"] == COVERED["answer"]
    assert body["citations"][0]["section"] == "1.4.3"
    expected = 100 * PRICE_PER_MTOK["input"] / 1_000_000 + 10 * PRICE_PER_MTOK["output"] / 1_000_000
    assert body["cost_usd"] == pytest.approx(expected)


def test_ask_not_covered_still_reports_cost(paths):
    client = FakeClaude({"record_answer": [{"answer": "x", "cited_sections": [], "covered": False}]})
    body = make_api(paths, client).post("/api/ask", json={"question": "what is a test oracle"}).json()
    assert body["covered"] is False
    assert body["cost_usd"] > 0


def test_ask_with_no_matching_sections_makes_no_call(paths):
    client = FakeClaude()
    body = make_api(paths, client).post("/api/ask", json={"question": "how do I bake bread"}).json()
    assert body["covered"] is False
    assert body["cost_usd"] == 0
    assert client.requests == []


def test_ask_with_unknown_cert_is_400(paths):
    response = make_api(paths, FakeClaude()).post("/api/ask", json={"question": "test", "cert": "NOPE"})
    assert response.status_code == 400
    assert "unknown cert" in response.json()["error"]


def test_ask_with_empty_question_is_400(paths):
    response = make_api(paths, FakeClaude()).post("/api/ask", json={"question": "  ?? "})
    assert response.status_code == 400
    assert "error" in response.json()


def test_ask_without_question_field_is_400_json(paths):
    response = make_api(paths, FakeClaude()).post("/api/ask", json={})
    assert response.status_code == 400
    assert "question" in response.json()["error"]


def test_ask_with_missing_chunks_is_409_with_command(tmp_path):
    missing = Paths(chunks=tmp_path / "chunks.jsonl", exams=tmp_path / "e.jsonl", results=tmp_path / "r.jsonl")
    response = make_api(missing, FakeClaude()).post("/api/ask", json={"question": "test oracle"})
    assert response.status_code == 409
    assert "app.ingest" in response.json()["error"]


def test_ask_without_key_is_503(paths, no_key):
    response = make_api(paths).post("/api/ask", json={"question": "what is a test oracle"})
    assert response.status_code == 503
    assert "ANTHROPIC_API_KEY" in response.json()["error"]


def test_ask_api_failure_is_502(paths):
    error = anthropic.APIConnectionError(request=SimpleNamespace())
    response = make_api(paths, FakeClaude({"record_answer": [error]})).post(
        "/api/ask", json={"question": "what is a test oracle"})
    assert response.status_code == 502
    assert "Claude API call failed" in response.json()["error"]


def test_cert_quiz_hides_answers_and_evidence(paths):
    client = FakeClaude({"record_question": [QUESTION], "record_choice": [PICK_B]})
    response = cert_start(make_api(paths, client))
    body = response.json()
    assert response.status_code == 200
    assert body["total"] == 1 and body["rejected"] == 0
    question = body["questions"][0]
    assert set(question) == {"number", "text", "options", "pick"}
    assert question["pick"] == 1
    assert question["options"]["b"] == "A source of expected results"
    assert "explanation" not in json.dumps(body)
    assert EVIDENCE not in json.dumps(body)
    assert body["cost_usd"] > 0


def test_cert_quiz_counts_rejected_attempts(paths):
    bad = {**QUESTION, "evidence": "words that are not in the section anywhere at all"}
    client = FakeClaude({"record_question": [bad, QUESTION], "record_choice": [PICK_B]})
    body = cert_start(make_api(paths, client)).json()
    assert body["total"] == 1
    assert body["rejected"] == 1


def test_cert_quiz_with_no_passing_question_is_502(paths):
    client = FakeClaude({"record_question": [None, None]})
    response = cert_start(make_api(paths, client), count=1)
    assert response.status_code == 502


def test_cert_quiz_grades_right_and_wrong_and_shows_explanation(paths):
    client = FakeClaude({"record_question": [QUESTION], "record_choice": [PICK_B]})
    api = make_api(paths, client)
    quiz_id = cert_start(api).json()["quiz_id"]
    right = api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 1, "letters": ["b"]}).json()
    assert right == {"correct": ["b"], "explanation": QUESTION["explanation"],
                     "evidence": EVIDENCE, "citation": "CTFL 4.0.1, 1.4.3, page 22"} | {"right": True}


def test_wrong_answer_is_marked_wrong(paths):
    client = FakeClaude({"record_question": [QUESTION], "record_choice": [PICK_B]})
    api = make_api(paths, client)
    quiz_id = cert_start(api).json()["quiz_id"]
    body = api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 1, "letters": ["a"]}).json()
    assert body["right"] is False
    assert body["correct"] == ["b"]


def test_repeat_answer_returns_first_result_and_keeps_score(paths):
    client = FakeClaude({"record_question": [QUESTION], "record_choice": [PICK_B]})
    api = make_api(paths, client)
    quiz_id = cert_start(api).json()["quiz_id"]
    first = api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 1, "letters": ["a"]}).json()
    second = api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 1, "letters": ["b"]}).json()
    assert second == first
    status = api.get(f"/api/quiz/{quiz_id}").json()
    assert status == {"answered": 1, "right": 0, "total": 1, "verdict": None}


def test_unknown_quiz_and_question_are_404(paths):
    client = FakeClaude({"record_question": [QUESTION], "record_choice": [PICK_B]})
    api = make_api(paths, client)
    quiz_id = cert_start(api).json()["quiz_id"]
    assert api.get("/api/quiz/nope").status_code == 404
    assert api.post("/api/quiz/nope/answer", json={"number": 1, "letters": ["a"]}).status_code == 404
    assert api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 9, "letters": ["a"]}).status_code == 404


def test_wrong_number_of_letters_is_400(paths):
    client = FakeClaude({"record_question": [QUESTION], "record_choice": [PICK_B]})
    api = make_api(paths, client)
    quiz_id = cert_start(api).json()["quiz_id"]
    response = api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 1, "letters": ["a", "b"]})
    assert response.status_code == 400
    assert api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 1, "letters": ["z"]}).status_code == 400


def test_exam_quiz_needs_no_key_and_hides_answers(paths, no_key):
    api = make_api(paths)
    body = exam_start(api).json()
    assert body["total"] == 3
    assert body["cost_usd"] == 0.0
    assert {q["pick"] for q in body["questions"]} == {1, 2}
    assert "correct" not in json.dumps(body)


def test_exam_quiz_answer_has_null_explanation_and_citation(paths, no_key):
    api = make_api(paths)
    quiz_id = exam_start(api).json()["quiz_id"]
    body = api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 2, "letters": ["c", "a"]}).json()
    assert body == {"right": True, "correct": ["a", "c"], "explanation": None,
                    "evidence": None, "citation": None}


def test_exam_quiz_pick_two_needs_two_different_letters(paths, no_key):
    api = make_api(paths)
    quiz_id = exam_start(api).json()["quiz_id"]
    assert api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 2, "letters": ["a", "a"]}).status_code == 400
    assert api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 2, "letters": ["a"]}).status_code == 400


def test_exam_quiz_passes_at_65_percent_and_fails_below(paths, no_key):
    api = make_api(paths)
    quiz_id = exam_start(api).json()["quiz_id"]
    api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 1, "letters": ["b"]})
    api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 2, "letters": ["a", "b"]})
    assert api.get(f"/api/quiz/{quiz_id}").json()["verdict"] is None
    api.post(f"/api/quiz/{quiz_id}/answer", json={"number": 3, "letters": ["b"]})
    status = api.get(f"/api/quiz/{quiz_id}").json()
    assert status == {"answered": 3, "right": 1, "total": 3, "verdict": "FAIL"}
    quiz_id = exam_start(api).json()["quiz_id"]
    for number, letters in ((1, ["b"]), (2, ["a", "c"]), (3, ["a"])):
        api.post(f"/api/quiz/{quiz_id}/answer", json={"number": number, "letters": letters})
    assert api.get(f"/api/quiz/{quiz_id}").json()["verdict"] == "PASS"


def test_exam_quiz_count_limits_questions(paths, no_key):
    body = exam_start(make_api(paths), count=2).json()
    assert body["total"] == 2


def test_exam_quiz_shuffle_keeps_every_question(paths, no_key):
    body = exam_start(make_api(paths), shuffle=True).json()
    assert sorted(q["text"] for q in body["questions"]) == sorted(row["question"] for row in EXAM_ROWS)


@pytest.mark.parametrize("body", [
    {"mode": "cert", "exam": "ctfl-exam-a"},
    {"mode": "cert"},
    {"mode": "exam", "cert": "CTFL"},
    {"mode": "exam"},
    {"mode": "exam", "exam": "ctfl-exam-a", "chapter": 4},
    {"mode": "cert", "cert": "CTFL", "shuffle": True},
    {"mode": "cert", "cert": "CTFL", "count": 0},
    {"mode": "video", "cert": "CTFL"},
])
def test_bad_quiz_options_are_400(paths, no_key, body):
    response = make_api(paths).post("/api/quiz/start", json=body)
    assert response.status_code == 400
    assert "error" in response.json()


def test_unknown_exam_is_400(paths, no_key):
    response = make_api(paths).post("/api/quiz/start", json={"mode": "exam", "exam": "ctfl-exam-z"})
    assert response.status_code == 400
    assert "unknown exam" in response.json()["error"]


def test_unknown_chapter_is_400(paths):
    response = cert_start(make_api(paths, FakeClaude()), chapter=9)
    assert response.status_code == 400


def test_cert_quiz_without_key_is_503(paths, no_key):
    assert cert_start(make_api(paths)).status_code == 503


def test_exam_quiz_with_missing_exams_file_is_409(tmp_path, no_key):
    missing = Paths(chunks=tmp_path / "c.jsonl", exams=tmp_path / "exams.jsonl", results=tmp_path / "r.jsonl")
    response = exam_start(make_api(missing))
    assert response.status_code == 409
    assert "app.exams" in response.json()["error"]


def test_exams_lists_ids(paths):
    assert make_api(paths).get("/api/exams").json() == {"exams": ["ctfl-exam-a"]}


def test_exams_missing_file_is_409(tmp_path):
    missing = Paths(chunks=tmp_path / "c.jsonl", exams=tmp_path / "exams.jsonl", results=tmp_path / "r.jsonl")
    response = make_api(missing).get("/api/exams")
    assert response.status_code == 409
    assert "app.exams" in response.json()["error"]


def test_exam_check_summarises_saved_results_without_claude(paths, no_key):
    body = make_api(paths).get("/api/exam-check").json()
    by_id = {row["exam_id"]: row for row in body["exams"]}
    assert by_id["ctfl-exam-a"] == {"exam_id": "ctfl-exam-a", "total": 3, "right": 2,
                                    "percent": 66.6, "passed": True}
    assert by_id["ctfl-exam-b"]["passed"] is False


def test_exam_check_missing_results_is_409_with_command(tmp_path):
    missing = Paths(chunks=tmp_path / "c.jsonl", exams=tmp_path / "e.jsonl", results=tmp_path / "exam_check.jsonl")
    response = make_api(missing).get("/api/exam-check")
    assert response.status_code == 409
    assert "app.exam_check" in response.json()["error"]


@pytest.mark.paid
def test_real_question_through_api_ask():
    from app.web import create_app as real_app

    api = TestClient(real_app())
    response = api.post("/api/ask", json={"question": "what are the seven testing principles", "cert": "CTFL"})
    if response.status_code == 409:
        pytest.skip(response.json()["error"])
    body = response.json()
    assert response.status_code == 200
    assert body["covered"] is True
    assert body["citations"]
    assert any(citation["cert"] == "CTFL" for citation in body["citations"])
    assert body["cost_usd"] > 0
