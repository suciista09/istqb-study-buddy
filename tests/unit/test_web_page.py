"""Unit tests for the study page served at GET / (app/web/index.html)."""

import json
import re

from fastapi.testclient import TestClient

from app.web import Paths, create_app

SAMPLE_QUESTION = "Which is a test oracle?"
SAMPLE_OPTION = "A source of expected results"


def page_text(tmp_path) -> str:
    """Return the body of GET / after the server has some exam data on disk."""
    exams = tmp_path / "exams.jsonl"
    row = {"exam_id": "ctfl-exam-a", "cert": "CTFL", "number": 1, "question": SAMPLE_QUESTION,
           "options": {"a": "A tool", "b": SAMPLE_OPTION}, "pick": 1, "correct": ["b"]}
    exams.write_text(json.dumps(row) + "\n", encoding="utf-8")
    paths = Paths(chunks=tmp_path / "c.jsonl", exams=exams, results=tmp_path / "r.jsonl")
    response = TestClient(create_app(paths=paths)).get("/")
    assert response.status_code == 200
    return response.text


def test_root_returns_the_html_page(tmp_path):
    response = TestClient(create_app(paths=Paths(chunks=tmp_path / "c", exams=tmp_path / "e",
                                                 results=tmp_path / "r"))).get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>ISTQB study buddy</title>" in response.text


def test_page_has_the_three_tabs_with_ask_first(tmp_path):
    html = page_text(tmp_path)
    for label, hash_name in (("Ask", "ask"), ("Practice quiz", "quiz"), ("Exam check", "exam-check")):
        assert f'href="#{hash_name}"' in html
        assert f">{label}</a>" in html
    ask_tag = re.search(r'<section id="ask"[^>]*>', html).group(0)
    quiz_tag = re.search(r'<section id="quiz"[^>]*>', html).group(0)
    assert "hidden" not in ask_tag
    assert "hidden" in quiz_tag


def test_page_holds_no_answer_data(tmp_path):
    html = page_text(tmp_path)
    assert SAMPLE_QUESTION not in html
    assert SAMPLE_OPTION not in html


def test_page_loads_nothing_from_outside(tmp_path):
    html = page_text(tmp_path)
    assert "<link" not in html
    assert "http://" not in html
    assert "https://" not in html
    assert "<script src" not in html


def test_page_inserts_api_text_as_text_only(tmp_path):
    html = page_text(tmp_path)
    assert "innerHTML" not in html
    assert "insertAdjacentHTML" not in html
    assert "outerHTML" not in html


def shared_control_rule(html: str) -> str:
    """Return the body of the CSS rule that styles text, number, select and button together."""
    style = re.search(r"<style>(.*?)</style>", html, re.DOTALL).group(1)
    style = re.sub(r"/\*.*?\*/", "", style, flags=re.DOTALL)
    wanted = {"input[type=text]", "input[type=number]", "select", "button"}
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", style):
        names = {part.strip() for part in selectors.split(",")}
        if wanted <= names:
            return body
    raise AssertionError("no CSS rule styles text, number, select and button together")


def test_css_gives_inputs_selects_and_buttons_one_height(tmp_path):
    body = shared_control_rule(page_text(tmp_path))
    assert "height: 2.5rem" in body
    assert "box-sizing: border-box" in body
    assert "border: 1px solid" in body
    assert "border-radius: 6px" in body


def test_css_keeps_checkbox_and_radio_labels_on_one_line(tmp_path):
    html = page_text(tmp_path)
    assert "label:has(> input[type=checkbox])" in html
    assert "label:has(> input[type=radio])" in html
