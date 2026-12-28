"""Acceptance tests for issue #6: answer a question with citations.

One test per acceptance criterion. Everything except the paid test uses a fake
Claude client and small fake chunks in a temporary folder, so no API call is made.
The paid test asks three real questions and needs data/processed/chunks.jsonl.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import pytest

from app.answer import CREDIT, MODEL, NOT_COVERED, AnswerError, answer, main
from app.search import CHUNKS_PATH, SearchError

ROOT = Path(__file__).resolve().parents[2]

FAKE_CHUNKS = [
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2", "title": "Black-box test techniques",
     "page": 40, "text": "Black-box techniques derive tests from the specification, not the code."},
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "1.4.3", "title": "Test oracles",
     "page": 22, "text": "A test oracle is a source of information for determining the expected result."},
    {"cert": "CT-AI", "syllabus_version": "2.0", "section": "2.1", "title": "Test oracles for AI",
     "page": 10, "text": "An oracle for an AI system may be hard to define in advance."},
    {"cert": "CT-GenAI", "syllabus_version": "1.1", "section": "3.1", "title": "Hallucinations",
     "page": 20, "text": "Hallucinations are plausible but wrong answers from a language model."},
]


class FakeClient:
    """Stands in for anthropic.Anthropic. Records requests and returns a canned tool call."""

    def __init__(self, reply=None, error=None):
        self.reply = reply
        self.error = error
        self.requests = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        """Record the request, then return a response or raise the configured error."""
        self.requests.append(kwargs)
        if self.error is not None:
            raise self.error
        reply = self.reply(kwargs) if callable(self.reply) else self.reply
        block = SimpleNamespace(type="tool_use", name="record_answer", input=reply)
        return SimpleNamespace(content=[block])


@pytest.fixture
def chunks_file(tmp_path):
    """Write the fake chunks to a JSON lines file and return its path."""
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in FAKE_CHUNKS) + "\n", encoding="utf-8")
    return path


def sent_number(request: dict, label: str) -> int:
    """Return the number the request gave the section whose header contains the label."""
    for line in request["messages"][0]["content"].splitlines():
        if line.startswith("[") and label in line:
            return int(line[1:line.index("]")])
    raise AssertionError(f"{label} was not sent to the model")


def cites_oracle(request: dict, extra=()) -> dict:
    """Return a covered reply that cites the CTFL test oracle section, plus extra values."""
    return {"answer": "A test oracle gives the expected result.",
            "cited_sections": [sent_number(request, "CTFL 4.0.1, 1.4.3"), *extra],
            "covered": True}


# --- Criterion 1: answer() searches the top 5 sections, sends only those to Haiku,
# and returns {answer, citations, covered} with cert, section, title and page per citation

def test_criterion_1_returns_answer_and_citations_from_top_five_sections(chunks_file):
    client = FakeClient(cites_oracle)

    result = answer("what is a test oracle", client=client, path=chunks_file)

    assert set(result) == {"answer", "citations", "covered"}
    assert result["covered"] is True
    assert result["answer"] == "A test oracle gives the expected result."
    citation = result["citations"][0]
    assert {"cert", "section", "title", "page"} <= set(citation)
    assert (citation["cert"], citation["section"], citation["title"], citation["page"]) == (
        "CTFL", "1.4.3", "Test oracles", 22)
    request = client.requests[0]
    assert request["model"] == MODEL == "claude-haiku-5-5"
    sent = request["messages"][0]["content"]
    assert "A test oracle is a source" in sent


def test_criterion_1_sends_at_most_five_sections(tmp_path):
    chunks = [{"cert": "CTFL", "syllabus_version": "4.0.1", "section": f"2.{n}", "title": f"Widget {n}",
               "page": n, "text": "widget " * (n + 1)} for n in range(1, 9)]
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in chunks) + "\n", encoding="utf-8")
    client = FakeClient({"answer": "x", "cited_sections": [1], "covered": True})

    answer("widget", client=client, path=path)

    sent = client.requests[0]["messages"][0]["content"]
    assert sum(1 for line in sent.splitlines() if line.startswith("[")) == 5


# --- Criterion 2: every citation is one of the sections sent; invented ones are dropped,
# and with no valid citation left covered is false

def test_criterion_2_invented_citations_are_dropped(chunks_file):
    client = FakeClient(lambda req: cites_oracle(req, extra=(99, 0, -3, "2", True)))

    result = answer("test oracle", client=client, path=chunks_file)

    assert [c["section"] for c in result["citations"]] == ["1.4.3"]
    assert result["covered"] is True


def test_criterion_2_only_invented_citations_means_not_covered(chunks_file):
    client = FakeClient({"answer": "Some text.", "cited_sections": [42, 43], "covered": True})

    result = answer("test oracle", client=client, path=chunks_file)

    assert result == {"answer": NOT_COVERED, "citations": [], "covered": False}


# --- Criterion 3: when the sections don't answer, covered is false and the answer says so

def test_criterion_3_uncovered_question_says_syllabi_do_not_cover_it(chunks_file):
    client = FakeClient({"answer": "Bake at 200 C for 30 minutes.", "cited_sections": [], "covered": False})

    result = answer("how do I bake bread", client=client, path=chunks_file)

    assert result["covered"] is False
    assert "do not cover" in result["answer"]
    assert "200 C" not in result["answer"], "general knowledge must not reach the learner"
    assert result["citations"] == []


def test_criterion_3_no_matching_section_does_not_ask_the_model(chunks_file):
    client = FakeClient({"answer": "x", "cited_sections": [1], "covered": True})

    result = answer("zebra", client=client, path=chunks_file)

    assert result["covered"] is False
    assert "do not cover" in result["answer"]
    assert client.requests == []


# --- Criterion 4: cert works like search; an unknown cert gives the same error

def test_criterion_4_cert_limits_the_sections_sent(chunks_file):
    client = FakeClient({"answer": "x", "cited_sections": [1], "covered": True})

    result = answer("test oracle", cert="CT-AI", client=client, path=chunks_file)

    sent = client.requests[0]["messages"][0]["content"]
    assert "CT-AI" in sent
    assert "CTFL" not in sent and "CT-GenAI" not in sent
    assert {c["cert"] for c in result["citations"]} <= {"CT-AI"}


def test_criterion_4_unknown_cert_gives_the_search_error(chunks_file):
    with pytest.raises(SearchError, match="CTFL, CT-AI, CT-GenAI"):
        answer("test oracle", cert="ISTQB", client=FakeClient({}), path=chunks_file)


def test_criterion_4_unknown_cert_from_the_command_line_prints_one_line(chunks_file, capsys):
    code = main(["test oracle", "--cert", "ISTQB"], client=FakeClient({}), path=chunks_file)

    captured = capsys.readouterr()
    assert code == 1
    assert "ISTQB" in captured.err and "CTFL, CT-AI, CT-GenAI" in captured.err
    assert "Traceback" not in captured.err


# --- Criterion 5: the command prints the answer, the citations as
# 'CTFL 4.0.1, 1.4.3, page 22', then the ISTQB credit line

def test_criterion_5_command_prints_answer_citations_then_credit(chunks_file, capsys):
    code = main(["what is a test oracle"], client=FakeClient(cites_oracle), path=chunks_file)

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert lines[0] == "A test oracle gives the expected result."
    assert "CTFL 4.0.1, 1.4.3, page 22" in lines
    assert lines[-1] == CREDIT
    assert lines.index("CTFL 4.0.1, 1.4.3, page 22") < len(lines) - 1


def test_criterion_5_module_entry_point_is_runnable():
    """Check that 'python -m app.answer --help' runs and shows the question argument."""
    result = subprocess.run([sys.executable, "-m", "app.answer", "--help"],
                            cwd=ROOT, capture_output=True, text=True, timeout=60)

    assert result.returncode == 0
    assert "question" in result.stdout and "--cert" in result.stdout


# --- Criterion 6: a missing API key or failed API call gives a clear message, no stack trace

def test_criterion_6_missing_api_key_gives_clear_message(chunks_file, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(AnswerError, match="ANTHROPIC_API_KEY is not set"):
        answer("test oracle", path=chunks_file)


def test_criterion_6_failed_api_call_gives_clear_message(chunks_file, capsys):
    class ServiceDown(anthropic.APIError):
        def __init__(self):
            Exception.__init__(self, "service unavailable")

    code = main(["test oracle"], client=FakeClient(error=ServiceDown()), path=chunks_file)

    captured = capsys.readouterr()
    assert code == 1
    assert "service unavailable" in captured.err
    assert "Traceback" not in captured.err


def test_criterion_6_entry_point_without_key_prints_no_stack_trace():
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    result = subprocess.run([sys.executable, "-m", "app.answer", "what is a test oracle"],
                            cwd=ROOT, capture_output=True, text=True, timeout=60, env=env)

    assert result.returncode == 1
    assert result.stderr.startswith("error: ")
    assert "Traceback" not in result.stderr


# --- Criterion 6 (command line): a missing key is printed as one line, with no stack trace

def test_criterion_6_missing_api_key_from_command_line_prints_message(chunks_file, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    code = main(["test oracle"], path=chunks_file)

    captured = capsys.readouterr()
    assert code == 1
    assert "ANTHROPIC_API_KEY is not set" in captured.err
    assert "Traceback" not in captured.err


# --- Edge cases the story implies: empty question, missing chunks, odd model replies

def test_edge_empty_question_gives_clear_error(chunks_file, capsys):
    code = main([""], client=FakeClient({}), path=chunks_file)

    captured = capsys.readouterr()
    assert code == 1
    assert "the question is empty" in captured.err
    assert "Traceback" not in captured.err


def test_edge_missing_chunks_file_gives_clear_error(tmp_path, capsys):
    code = main(["test oracle"], client=FakeClient({}), path=tmp_path / "missing.jsonl")

    captured = capsys.readouterr()
    assert code == 1
    assert "missing.jsonl not found" in captured.err
    assert "Traceback" not in captured.err


def test_edge_cert_is_case_insensitive(chunks_file):
    client = FakeClient(lambda req: cites_oracle(req))

    result = answer("test oracle", cert="ctfl", client=client, path=chunks_file)

    assert result["covered"] is True
    assert {c["cert"] for c in result["citations"]} == {"CTFL"}


def test_edge_empty_answer_text_means_not_covered(chunks_file):
    client = FakeClient({"answer": "   ", "cited_sections": [1], "covered": True})

    result = answer("test oracle", client=client, path=chunks_file)

    assert result == {"answer": NOT_COVERED, "citations": [], "covered": False}


def test_edge_cited_sections_that_are_not_a_list_mean_not_covered(chunks_file):
    client = FakeClient({"answer": "Some text.", "cited_sections": "1", "covered": True})

    result = answer("test oracle", client=client, path=chunks_file)

    assert result == {"answer": NOT_COVERED, "citations": [], "covered": False}


def test_edge_repeated_citation_is_listed_once(chunks_file):
    client = FakeClient(lambda req: cites_oracle(req, extra=(1,)))

    result = answer("test oracle", client=client, path=chunks_file)

    assert [c["section"] for c in result["citations"]] == ["1.4.3"]


def test_edge_reply_without_record_answer_call_gives_clear_error(chunks_file, capsys):
    class Truncated:
        messages = SimpleNamespace(create=lambda **kw: SimpleNamespace(content=[], stop_reason="max_tokens"))

    code = main(["test oracle"], client=Truncated(), path=chunks_file)

    captured = capsys.readouterr()
    assert code == 1
    assert "stop reason: max_tokens" in captured.err
    assert "Traceback" not in captured.err


# --- Criterion 7: unit and acceptance tests make no API call; one paid test asks 3 real questions

def test_criterion_7_fake_client_means_no_real_client_is_built(chunks_file, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a real Anthropic client was built in a non-paid test")

    monkeypatch.setattr(anthropic, "Anthropic", forbidden)
    client = FakeClient({"answer": "x", "cited_sections": [1], "covered": True})

    result = answer("test oracle", client=client, path=chunks_file)

    assert result["covered"] is True
    assert len(client.requests) == 1


@pytest.mark.paid
@pytest.mark.skipif(not CHUNKS_PATH.exists(), reason="needs data/processed/chunks.jsonl")
def test_criterion_7_paid_three_real_questions_check_covered_and_citations():
    from app.answer import make_client
    from app.search import load_chunks

    known = {(c["cert"], c["syllabus_version"], c["section"]) for c in load_chunks()}
    client = make_client()
    expected = {
        "what is a test oracle": True,
        "what is black-box testing": True,
        "how do I bake bread": False,
    }
    for question, covered in expected.items():
        result = answer(question, client=client)
        assert result["covered"] is covered, question
        for citation in result["citations"]:
            assert (citation["cert"], citation["syllabus_version"], citation["section"]) in known
