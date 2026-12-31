"""Acceptance tests for issue #16: the study page (app/web/index.html) with three screens.

One test per acceptance criterion (1-12), named after it, plus edge cases the story implies.
The page's JavaScript is not run here (no browser in the suite; the story makes browser tests
optional). Criteria about what the script does are checked by reading the page text, and the
API calls the script makes are checked against the real routes with a fake Claude client.
No test calls the real API and no test costs money.
"""

import json
import random
import re

import pytest
from fastapi.testclient import TestClient

from app import web
from app.web import Paths, create_app
from tests.acceptance.test_issue_14 import (EXAM_ROWS, RESULT_ROWS, SECTION, FakeClaude, PICK_B,
                                            QUESTION, COVERED)

PAGE_FILE = web.PAGE_PATH
NOT_COVERED = {"answer": "x", "cited_sections": [], "covered": False}
PAGE_CHECK_MESSAGE = "The ISTQB syllabi do not cover this question"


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


def page_source(paths) -> str:
    """Return the page as GET / serves it."""
    response = api_for(paths).get("/")
    assert response.status_code == 200
    return response.text


def script_source(paths) -> str:
    """Return only the inline JavaScript of the page."""
    return re.search(r"<script>(.*?)</script>", page_source(paths), re.S).group(1)


def element_tag(html: str, element_id: str) -> str:
    """Return the opening tag of the element with this id."""
    return re.search(rf'<[a-z]+ id="{element_id}"[^>]*>', html).group(0)


def cert_quiz_client():
    """Return a fake client that writes one valid cert question and self-checks it."""
    return FakeClaude({"record_question": [QUESTION], "record_choice": [PICK_B, PICK_B]})


def start_exam(api, exam="ctfl-exam-a", **extra):
    """POST an exam quiz start and return the response."""
    return api.post("/api/quiz/start", json={"mode": "exam", "exam": exam, **extra})


def answer(api, quiz_id, number, letters):
    """POST one answer and return the response."""
    return api.post(f"/api/quiz/{quiz_id}/answer", json={"number": number, "letters": letters})


# Criterion 1: GET / serves the one HTML file, with inline CSS and JavaScript and nothing from outside.

def test_criterion_1_root_serves_the_page_file(paths):
    response = api_for(paths).get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text == PAGE_FILE.read_text(encoding="utf-8")


def test_criterion_1_page_is_one_file_with_no_outside_assets(paths):
    html = page_source(paths)
    assert "<style>" in html
    assert "<script>" in html
    assert "<link" not in html
    assert "<script src" not in html
    assert not re.search(r"https?://", html)


def test_criterion_1_server_entry_point_serves_the_page_on_port_8000(monkeypatch, paths):
    calls = []
    monkeypatch.setattr(web.uvicorn, "run", lambda app, **kwargs: calls.append((app, kwargs)))
    web.main()
    app, kwargs = calls[0]
    assert kwargs == {"host": "127.0.0.1", "port": 8000}
    assert any(route.path == "/" for route in app.routes)


# Criterion 2: three tabs, Ask first, tab kept in the URL hash.

def test_criterion_2_three_tabs_are_linked_by_hash(paths):
    html = page_source(paths)
    for label, hash_name in (("Ask", "ask"), ("Practice quiz", "quiz"), ("Exam check", "exam-check")):
        assert f'<a href="#{hash_name}" data-tab="{hash_name}">{label}</a>' in html


def test_criterion_2_ask_opens_first_and_other_tabs_start_hidden(paths):
    html = page_source(paths)
    assert "hidden" not in element_tag(html, "ask")
    assert "hidden" in element_tag(html, "quiz")
    assert "hidden" in element_tag(html, "exam-check")


def test_criterion_2_tab_comes_from_the_hash_and_survives_reload(paths):
    script = script_source(paths)
    assert 'const TABS = ["ask", "quiz", "exam-check"];' in script
    assert "location.hash" in script
    assert 'addEventListener("hashchange", showTab)' in script
    assert 'return TABS.includes(name) ? name : "ask";' in script


# Criterion 3: Ask has a question box, syllabus picker, Ask button, answer, chips and credit.

def test_criterion_3_ask_form_has_question_picker_and_button(paths):
    html = page_source(paths)
    assert '<input id="question" type="text"' in html
    options = re.findall(r'<option value="([^"]*)">', html.split('id="ask-cert"')[1].split("</select>")[0])
    assert options == ["", "CTFL", "CT-AI", "CT-GenAI"]
    assert 'id="ask-button" type="submit">Ask</button>' in html
    assert 'id="ask-form"' in html


def test_criterion_3_chip_text_matches_the_citation_example(paths):
    client = FakeClaude({"record_answer": [COVERED]})
    citation = api_for(paths, client).post("/api/ask", json={"question": "what is a test oracle"}).json()["citations"][0]
    assert f"{citation['cert']} {citation['syllabus_version']}, {citation['section']}, page {citation['page']}" \
        == "CTFL 4.0.1, 1.4.3, page 22"


def test_criterion_3_not_covered_answer_has_no_citations_and_no_credit(paths):
    client = FakeClaude({"record_answer": [NOT_COVERED]})
    body = api_for(paths, client).post("/api/ask", json={"question": "what is a test oracle"}).json()
    assert body["covered"] is False
    assert body["citations"] == []
    assert PAGE_CHECK_MESSAGE in body["answer"]
    assert "result.covered ? CREDIT : " in script_source(paths)


def test_criterion_3_credit_line_is_the_one_from_answer_py(paths):
    from app.answer import CREDIT
    assert CREDIT in page_source(paths)


def test_criterion_3_enter_sends_because_the_question_is_in_a_form(paths):
    script = script_source(paths)
    assert 'ask-form").addEventListener("submit"' in script
    assert "event.preventDefault();" in script


def test_criterion_3_empty_question_shows_an_error_text(paths):
    response = api_for(paths, FakeClaude()).post("/api/ask", json={"question": "   ", "cert": None})
    assert response.status_code == 400
    assert response.json() == {"error": "the question is empty"}


def test_criterion_3_unknown_syllabus_shows_an_error_text(paths):
    response = api_for(paths, FakeClaude()).post("/api/ask", json={"question": "test oracle", "cert": "CT-XYZ"})
    assert response.status_code == 400
    assert "error" in response.json()


# Criterion 4: Practice quiz has a mode switch; new questions take syllabus, chapter, count;
# official exam takes the list from /api/exams and a shuffle box; Start calls /api/quiz/start.

def test_criterion_4_mode_switch_and_cert_fields(paths):
    html = page_source(paths)
    assert '<input type="radio" name="mode" value="cert" checked> New questions' in html
    assert '<input type="radio" name="mode" value="exam"> Official exam' in html
    assert 'id="quiz-cert"' in html
    assert 'id="quiz-chapter" type="number"' in html
    assert 'id="quiz-count" type="number" min="1" value="5"' in html


def test_criterion_4_exam_mode_lists_exams_and_has_shuffle_box(paths):
    html = page_source(paths)
    assert 'id="quiz-exam"' in html
    assert 'id="quiz-shuffle" type="checkbox"' in html
    assert api_for(paths).get("/api/exams").json() == {"exams": ["ctfl-exam-a", "ctfl-exam-b"]}


def test_criterion_4_start_calls_quiz_start_in_both_modes(paths):
    script = script_source(paths)
    assert 'post("/api/quiz/start", body)' in script
    assert start_exam(api_for(paths)).status_code == 200
    started = api_for(paths, cert_quiz_client()).post(
        "/api/quiz/start", json={"mode": "cert", "cert": "CTFL", "count": 1})
    assert started.status_code == 200


def test_criterion_4_exam_list_edge_case_missing_file_shows_error_text(tmp_path):
    no_file = Paths(chunks=tmp_path / "c", exams=tmp_path / "missing.jsonl", results=tmp_path / "r")
    response = api_for(no_file).get("/api/exams")
    assert response.status_code == 409
    assert "missing.jsonl not found" in response.json()["error"]


# Criterion 5: one question at a time, "Question N of M", radio for pick 1, checkbox for pick 2,
# Submit disabled until the right number is picked.

def test_criterion_5_progress_text_and_input_types(paths):
    script = script_source(paths)
    assert "`Question ${question.number} of ${quiz.total}`" in script
    assert 'question.pick === 2 ? "checkbox" : "radio"' in script


def test_criterion_5_submit_starts_disabled_and_needs_the_right_count(paths):
    html = page_source(paths)
    assert 'id="submit-button" type="submit" disabled>Submit</button>' in html
    script = script_source(paths)
    assert "$(\"submit-button\").disabled = picked !== question.pick;" in script


def test_criterion_5_select_two_question_is_served_with_pick_two(paths):
    body = start_exam(api_for(paths), count=3).json()
    second = body["questions"][1]
    assert second["number"] == 2
    assert second["pick"] == 2
    assert set(second["options"]) == {"a", "b", "c", "d"}


def test_criterion_5_server_refuses_wrong_number_of_letters(paths):
    api = api_for(paths)
    quiz_id = start_exam(api, count=3).json()["quiz_id"]
    response = answer(api, quiz_id, 2, ["a"])
    assert response.status_code == 400
    assert "needs 2 different letter(s)" in response.json()["error"]


# Criterion 6: after Submit, Right or Wrong, correct letters, explanation, evidence, citation
# (new questions only), then Next. Options cannot change after Submit.

def test_criterion_6_feedback_shows_verdict_and_correct_letters(paths):
    script = script_source(paths)
    assert 'verdict.textContent = result.right ? "Right" : "Wrong";' in script
    assert "Correct ${result.correct.length > 1 ? \"answers\" : \"answer\"}" in script
    assert 'id="next-button" type="button">Next</button>' in page_source(paths)


def test_criterion_6_cert_answer_returns_explanation_evidence_and_citation(paths):
    api = api_for(paths, cert_quiz_client())
    quiz_id = api.post("/api/quiz/start", json={"mode": "cert", "cert": "CTFL", "count": 1}).json()["quiz_id"]
    body = answer(api, quiz_id, 1, ["b"]).json()
    assert body["right"] is True
    assert body["correct"] == ["b"]
    assert body["explanation"]
    assert body["evidence"]
    assert body["citation"]


def test_criterion_6_exam_answer_has_no_explanation(paths):
    api = api_for(paths)
    quiz_id = start_exam(api, count=1).json()["quiz_id"]
    body = answer(api, quiz_id, 1, ["b"]).json()
    assert body["explanation"] is None
    assert body["evidence"] is None
    assert body["citation"] is None


def test_criterion_6_options_are_locked_after_submit(paths):
    script = script_source(paths)
    assert "function showFeedback(question, result) {\n  for (const input of document.querySelectorAll(\"#options input\")) {\n    input.disabled = true;" in script
    assert 'setVisible($("submit-button"), false);' in script


# Criterion 7: score "4/5", PASS or FAIL at 65% in exam mode, Start again, count of rejected questions.

def test_criterion_7_score_and_pass_fail_text(paths):
    script = script_source(paths)
    assert "`Score: ${status.right}/${status.total}`" in script
    assert 'id="restart-button" type="button">Start again</button>' in page_source(paths)


def test_criterion_7_exam_passes_at_65_percent(tmp_path):
    rows = [{"exam_id": "pass-exam", "cert": "CTFL", "number": n, "question": f"Q{n}?",
             "options": {"a": "right", "b": "wrong"}, "pick": 1, "correct": ["a"]} for n in range(1, 21)]
    paths = Paths(chunks=tmp_path / "c", exams=write_jsonl(tmp_path / "e.jsonl", rows),
                  results=tmp_path / "r")
    api = api_for(paths)
    for score, verdict in ((13, "PASS"), (12, "FAIL")):
        quiz_id = start_exam(api, exam="pass-exam").json()["quiz_id"]
        for number in range(1, 21):
            answer(api, quiz_id, number, ["a"] if number <= score else ["b"])
        assert api.get(f"/api/quiz/{quiz_id}").json() == {"answered": 20, "right": score, "total": 20,
                                                          "verdict": verdict}


def test_criterion_7_rejected_count_is_returned_for_cert_quizzes(paths):
    api = api_for(paths, cert_quiz_client())
    body = api.post("/api/quiz/start", json={"mode": "cert", "cert": "CTFL", "count": 1}).json()
    assert body["rejected"] == 0
    assert "rejected by the checks" in script_source(paths)


# Criterion 8: Exam check is a read-only table from /api/exam-check, with a note about the command line.

def test_criterion_8_table_has_exam_right_score_and_result(paths):
    html = page_source(paths)
    assert "<thead><tr><th>Exam</th><th>Right</th><th>Score</th><th>Result</th></tr></thead>" in html


def test_criterion_8_no_rerun_button_and_note_names_the_command(paths):
    section = page_source(paths).split('<section id="exam-check"')[1].split("</section>")[0]
    assert "<button" not in section
    assert "uv run python -m app.exam_check" in section
    assert "command-line step" in section


def test_criterion_8_summary_matches_saved_results(paths):
    rows = api_for(paths).get("/api/exam-check").json()["exams"]
    by_id = {row["exam_id"]: row for row in rows}
    assert by_id["ctfl-exam-a"]["right"] == 2 and by_id["ctfl-exam-a"]["total"] == 3
    assert by_id["ctfl-exam-a"]["passed"] is True
    assert by_id["ctfl-exam-b"]["passed"] is False


def test_criterion_8_missing_results_file_shows_error_text(tmp_path):
    no_results = Paths(chunks=tmp_path / "c", exams=tmp_path / "e", results=tmp_path / "missing.jsonl")
    response = api_for(no_results).get("/api/exam-check")
    assert response.status_code == 409
    assert "uv run python -m app.exam_check" in response.json()["error"]


# Criterion 9: "Working..." and disabled while Claude runs; every error shows its text on the page;
# no API key must not block Official exam mode or Exam check.

def test_criterion_9_busy_button_says_working_and_is_disabled(paths):
    script = script_source(paths)
    assert 'button.textContent = "Working...";' in script
    assert "button.disabled = true;" in script


def test_criterion_9_errors_go_on_the_page_not_only_the_console(paths):
    script = script_source(paths)
    assert "showError(\"ask-error\", error.message);" in script
    assert "showError(\"quiz-error\", error.message);" in script
    assert "console." not in script


def test_criterion_9_no_key_gives_visible_error_for_ask_and_cert_quiz(paths, no_key):
    api = api_for(paths)
    ask = api.post("/api/ask", json={"question": "what is a test oracle"})
    quiz = api.post("/api/quiz/start", json={"mode": "cert", "cert": "CTFL", "count": 1})
    assert ask.status_code == 503 and "ANTHROPIC_API_KEY" in ask.json()["error"]
    assert quiz.status_code == 503 and "ANTHROPIC_API_KEY" in quiz.json()["error"]


def test_criterion_9_no_key_does_not_block_official_exam_or_exam_check(paths, no_key):
    api = api_for(paths)
    assert api.get("/api/exams").status_code == 200
    assert start_exam(api).status_code == 200
    assert api.get("/api/exam-check").status_code == 200


# Criterion 10: API text is inserted with textContent, never as HTML.

def test_criterion_10_api_text_is_inserted_as_text_only(paths):
    script = script_source(paths)
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert unsafe not in script
    assert "$(\"ask-answer\").textContent = result.answer;" in script
    assert "$(\"quiz-text\").textContent = question.text;" in script


# Criterion 11: the cost of each Claude call is shown, small and quiet.

def test_criterion_11_ask_returns_a_cost_and_the_page_shows_it(paths):
    client = FakeClaude({"record_answer": [COVERED]})
    body = api_for(paths, client).post("/api/ask", json={"question": "what is a test oracle"}).json()
    assert body["cost_usd"] > 0
    assert 'id="ask-cost" class="quiet"' in page_source(paths)
    assert "`cost $${cost.toFixed(4)}`" in script_source(paths)


def test_criterion_11_cert_quiz_start_returns_a_cost(paths):
    body = api_for(paths, cert_quiz_client()).post(
        "/api/quiz/start", json={"mode": "cert", "cert": "CTFL", "count": 1}).json()
    assert body["cost_usd"] > 0
    assert 'id="quiz-cost" class="quiet"' in page_source(paths)


# Criterion 12: unit tests check the page (tests/unit/test_web_page.py). Here we check the page
# still has the three screens the unit tests look for, and that the file is where the story says.

def test_criterion_12_unit_test_file_for_the_page_exists():
    assert (PAGE_FILE.parents[2] / "tests" / "unit" / "test_web_page.py").exists()


def test_criterion_12_page_still_has_the_three_screens(paths):
    html = page_source(paths)
    for hash_name in ("ask", "quiz", "exam-check"):
        assert f'id="{hash_name}"' in html or f'href="#{hash_name}"' in html
