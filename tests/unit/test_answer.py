import json
from types import SimpleNamespace

import anthropic
import pytest

from app.answer import (
    CREDIT,
    MODEL,
    NOT_COVERED,
    AnswerError,
    answer,
    format_answer,
    main,
    read_tool_input,
    valid_citations,
)
from app.search import SearchError

FAKE_CHUNKS = [
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2", "title": "Black-box test techniques",
     "page": 40, "text": "Black-box techniques derive tests from the specification, not the code."},
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.3", "title": "White-box test techniques",
     "page": 42, "text": "White-box techniques use the structure of the code."},
    {"cert": "CT-AI", "syllabus_version": "2.0", "section": "2.1", "title": "Test oracles",
     "page": 10, "text": "A test oracle is a source of information for determining the expected result."},
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "1.2", "title": "Why is testing necessary",
     "page": 9, "text": "Testing reduces the risk of defects reaching users."},
]


class FakeClient:
    """Stands in for anthropic.Anthropic. Records each request and returns a canned tool input."""

    def __init__(self, tool_input=None, error=None):
        self.tool_input = tool_input
        self.error = error
        self.requests = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if self.error:
            raise self.error
        tool_input = self.tool_input(kwargs) if callable(self.tool_input) else self.tool_input
        block = SimpleNamespace(type="tool_use", name="record_answer", input=tool_input)
        return SimpleNamespace(content=[block])


@pytest.fixture
def chunks_file(tmp_path):
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in FAKE_CHUNKS) + "\n", encoding="utf-8")
    return path


def covered_reply(cited=(3,), text="A test oracle is a source of expected results."):
    return {"answer": text, "cited_sections": list(cited), "covered": True}


def number_of(request: dict, label: str) -> int:
    """Return the number the request gave to the section whose line contains the label."""
    for line in request["messages"][0]["content"].splitlines():
        if line.startswith("[") and label in line:
            return int(line[1:line.index("]")])
    raise AssertionError(f"{label} was not sent")


def oracle_reply(request, extra=()):
    """Return a covered reply that cites the CT-AI test oracle section, plus extra numbers."""
    return covered_reply(cited=(number_of(request, "CT-AI 2.0, 2.1"), *extra))


def test_covered_answer_returns_text_and_citations_with_fields(chunks_file):
    client = FakeClient(oracle_reply)
    result = answer("what is a test oracle", client=client, path=chunks_file)
    assert result["covered"] is True
    assert result["answer"] == "A test oracle is a source of expected results."
    assert result["citations"] == [{"cert": "CT-AI", "syllabus_version": "2.0", "section": "2.1",
                                    "title": "Test oracles", "page": 10}]


def test_request_uses_haiku_and_sends_only_matching_sections(chunks_file):
    client = FakeClient(oracle_reply)
    answer("oracle", client=client, path=chunks_file)
    request = client.requests[0]
    assert request["model"] == MODEL == "claude-haiku-5-5"
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    user_text = request["messages"][0]["content"]
    assert "A test oracle is a source" in user_text
    assert "White-box techniques use" not in user_text
    assert "Testing reduces" not in user_text


def test_only_top_k_sections_are_sent(tmp_path):
    chunks = [{"cert": "CTFL", "syllabus_version": "4.0.1", "section": f"3.{n}", "title": f"Topic {n}",
               "page": n, "text": "widget " * (n + 1)} for n in range(1, 8)]
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in chunks) + "\n", encoding="utf-8")
    client = FakeClient(covered_reply(cited=(1,)))
    answer("widget", client=client, path=path)
    user_text = client.requests[0]["messages"][0]["content"]
    assert "[5] CTFL" in user_text
    assert "[6] CTFL" not in user_text


def test_invented_citations_are_dropped(chunks_file):
    client = FakeClient(lambda req: oracle_reply(req, extra=(9, 0, -1, "2", True)))
    result = answer("test oracle", client=client, path=chunks_file)
    assert [c["section"] for c in result["citations"]] == ["2.1"]
    assert result["covered"] is True


def test_no_valid_citation_left_means_not_covered(chunks_file):
    client = FakeClient(covered_reply(cited=(42,)))
    result = answer("test oracle", client=client, path=chunks_file)
    assert result == {"answer": NOT_COVERED, "citations": [], "covered": False}


def test_model_saying_not_covered_gives_standard_message(chunks_file):
    reply = {"answer": "Bread is baked in an oven.", "cited_sections": [3], "covered": False}
    result = answer("how do I bake bread", client=FakeClient(reply), path=chunks_file)
    assert result["covered"] is False
    assert result["answer"] == NOT_COVERED
    assert result["citations"] == []


def test_empty_answer_text_is_not_covered(chunks_file):
    result = answer("test oracle", client=FakeClient(covered_reply(text="  ")), path=chunks_file)
    assert result["covered"] is False


def test_no_matching_sections_skips_the_model(chunks_file):
    client = FakeClient(covered_reply())
    result = answer("zebra", client=client, path=chunks_file)
    assert result == {"answer": NOT_COVERED, "citations": [], "covered": False}
    assert client.requests == []


def test_cert_limits_the_sections_sent(chunks_file):
    client = FakeClient(covered_reply(cited=(1,)))
    result = answer("test techniques", cert="CTFL", client=client, path=chunks_file)
    user_text = client.requests[0]["messages"][0]["content"]
    assert "CT-AI" not in user_text
    assert result["citations"][0]["cert"] == "CTFL"


def test_unknown_cert_gives_the_same_error_as_search(chunks_file):
    with pytest.raises(SearchError) as error:
        answer("oracle", cert="ISTQB", client=FakeClient(covered_reply()), path=chunks_file)
    assert "CTFL, CT-AI, CT-GenAI" in str(error.value)


def test_missing_api_key_is_a_clear_error(chunks_file, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(AnswerError, match="ANTHROPIC_API_KEY is not set"):
        answer("test oracle", path=chunks_file)


def test_api_failure_is_a_clear_error(chunks_file):
    class Boom(anthropic.APIError):
        def __init__(self):
            Exception.__init__(self, "service unavailable")

    with pytest.raises(AnswerError, match="service unavailable"):
        answer("test oracle", client=FakeClient(error=Boom()), path=chunks_file)


def test_partial_answer_is_covered_and_instructions_say_so(chunks_file):
    client = FakeClient(oracle_reply)
    result = answer("test oracle", client=client, path=chunks_file)
    assert result["covered"] is True
    system_text = client.requests[0]["system"][0]["text"]
    assert "fully or in part" in system_text
    assert "missing formal definition" in system_text


def test_reply_without_tool_call_raises_answer_error_with_stop_reason(chunks_file):
    class TextOnlyClient(FakeClient):
        def create(self, **kwargs):
            self.requests.append(kwargs)
            text = SimpleNamespace(type="text", text="I think the answer is")
            return SimpleNamespace(content=[text], stop_reason="max_tokens")

    with pytest.raises(AnswerError, match="stop reason: max_tokens"):
        answer("test oracle", client=TextOnlyClient(), path=chunks_file)


def test_read_tool_input_raises_when_no_record_answer_block():
    response = SimpleNamespace(content=[], stop_reason="end_turn")
    with pytest.raises(AnswerError, match="stop reason: end_turn"):
        read_tool_input(response)


def test_read_tool_input_returns_recorded_input():
    block = SimpleNamespace(type="tool_use", name="record_answer", input={"answer": "x"})
    assert read_tool_input(SimpleNamespace(content=[block], stop_reason="tool_use")) == {"answer": "x"}


def test_valid_citations_ignores_non_list_input(chunks_file):
    assert valid_citations(None, FAKE_CHUNKS) == []
    assert valid_citations("1", FAKE_CHUNKS) == []


def test_printed_output_has_answer_citations_and_credit(chunks_file, capsys):
    client = FakeClient(oracle_reply)
    assert main(["test oracle"], client=client, path=chunks_file) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "A test oracle is a source of expected results."
    assert "CT-AI 2.0, 2.1, page 10" in lines
    assert lines[-1] == CREDIT


def test_format_answer_for_not_covered_has_no_citations():
    text = format_answer({"answer": NOT_COVERED, "citations": [], "covered": False})
    assert "CTFL" not in text and text.endswith(CREDIT)


def test_cli_prints_one_line_error_without_traceback(chunks_file, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main(["test oracle"], path=chunks_file) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("error: ANTHROPIC_API_KEY is not set")
    assert "Traceback" not in captured.err


def test_cli_reports_missing_chunks_file(tmp_path, capsys):
    assert main(["test oracle"], client=FakeClient(covered_reply()), path=tmp_path / "none.jsonl") == 1
    assert "app.download" in capsys.readouterr().err


@pytest.mark.paid
def test_three_real_questions_check_covered_and_citation_validity():
    from app.answer import make_client
    from app.search import load_chunks

    known = {(c["cert"], c["syllabus_version"], c["section"]) for c in load_chunks()}
    client = make_client()
    expected = {"what is a test oracle": True,
                "what is black-box testing": True,
                "how do I bake bread": False}
    for question, covered in expected.items():
        result = answer(question, client=client)
        assert result["covered"] is covered, question
        for citation in result["citations"]:
            assert (citation["cert"], citation["syllabus_version"], citation["section"]) in known
