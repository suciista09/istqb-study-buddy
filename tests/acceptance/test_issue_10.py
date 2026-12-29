"""Acceptance tests for issue #10: the practice quiz generator (app/quiz.py).

One test per acceptance criterion, plus edge cases. A fake client stands in for the
Anthropic API and fake input stands in for the user, so no API call is made.
The paid test (criterion 10) is in tests/unit/test_quiz.py and needs real API access.
"""

import json
import random
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.answer import MODEL
from app.exam_check import new_usage
from app.quiz import (
    TOOL_NAME,
    build_parser,
    generate_questions,
    main,
    make_question,
    select_sections,
)

REPO = Path(__file__).resolve().parents[2]

SEC_143 = {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "1.4.3", "title": "Test oracles",
           "page": 22, "text": "A test oracle is a source of information for determining the expected result."}
SEC_421 = {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2.1", "title": "Equivalence partitioning",
           "page": 41, "text": "Equivalence partitioning divides input data into partitions that are expected to behave alike."}
SEC_42 = {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2", "title": "Black-box techniques",
          "page": 40, "text": "Black-box techniques derive tests from the specification of the system under test."}
SEC_AI = {"cert": "CT-AI", "syllabus_version": "2.0", "section": "2.1", "title": "AI oracles",
          "page": 10, "text": "An oracle for an AI system may be hard to define."}
ALL_CHUNKS = [SEC_143, SEC_421, SEC_42, SEC_AI]

GOOD = {
    "question": "What is a test oracle?",
    "options": ["A tester", "A source of information for determining the expected result", "A defect", "A tool"],
    "correct": "b",
    "explanation": "The syllabus defines a test oracle as a source of expected results.",
    "evidence": "A test oracle is a source of information for determining the expected result.",
}
PICK_B = {"picked": ["b"], "cited_sections": [1]}
PICK_A = {"picked": ["a"], "cited_sections": [1]}


class FakeClient:
    """Stands in for anthropic.Anthropic. Answers each call with the next scripted reply.

    A reply is a dict (tool input), an Exception (raised), or None (no tool call).
    """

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
        usage = SimpleNamespace(input_tokens=100, output_tokens=10,
                                cache_creation_input_tokens=0, cache_read_input_tokens=0)
        if reply is None:
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="no")], usage=usage)
        block = SimpleNamespace(type="tool_use", name=kwargs["tools"][0]["name"], input=reply)
        return SimpleNamespace(content=[block], usage=usage)


class AlwaysClient(FakeClient):
    """A fake client that answers every generation with GOOD and every chooser call with PICK_B."""

    def create(self, **kwargs):
        """Answer the question-writing call with GOOD, the chooser call with PICK_B."""
        self.requests.append(kwargs)
        tool = kwargs["tools"][0]["name"]
        reply = GOOD if tool == TOOL_NAME else PICK_B
        usage = SimpleNamespace(input_tokens=100, output_tokens=10,
                                cache_creation_input_tokens=0, cache_read_input_tokens=0)
        return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name=tool, input=reply)], usage=usage)


class FakeInput:
    """Stands in for input(). Returns scripted lines in order, then raises EOFError."""

    def __init__(self, lines):
        self.lines = list(lines)

    def __call__(self, prompt=""):
        """Return the next scripted line."""
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


def write_chunks(path: Path, chunks: list[dict]) -> Path:
    """Write chunks as JSON lines and return the path."""
    path.write_text("\n".join(json.dumps(c) for c in chunks) + "\n", encoding="utf-8")
    return path


def same_text(count: int) -> list[dict]:
    """Return count CTFL sections with GOOD's source text, numbered 1.4.1 to 1.4.count."""
    return [{**SEC_143, "section": f"1.4.{n}"} for n in range(1, count + 1)]


def bad(**changes) -> dict:
    """Return GOOD with some fields changed."""
    return {**GOOD, **changes}


# --- Criterion 1: the command makes `count` questions (default 5) from the syllabus, chapter if given

def test_criterion_1_count_defaults_to_five():
    assert build_parser().parse_args(["--cert", "CTFL"]).count == 5


def test_criterion_1_makes_count_questions_from_a_larger_pool(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", same_text(6))
    client = AlwaysClient([])
    code = main(["--cert", "CTFL", "--count", "3"], client=client, chunks_path=chunks,
                input_fn=FakeInput(["b", "b", "b"]), rng=random.Random(0))
    assert code == 0
    assert "Score: 3/3" in capsys.readouterr().out


def test_criterion_1_chapter_limits_the_sections_sent_to_claude(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", ALL_CHUNKS)
    client = AlwaysClient([])
    main(["--cert", "CTFL", "--chapter", "4", "--count", "2"], client=client, chunks_path=chunks,
         input_fn=FakeInput(["b", "b"]), rng=random.Random(0))
    for request in client.requests:
        text = request["messages"][0]["content"]
        assert "CTFL 4.0.1, 1.4.3" not in text and "CT-AI" not in text


def test_criterion_1_small_chapter_still_makes_count_questions(tmp_path):
    """A pool smaller than count (here 2 sections, count 5) should still make 5 questions."""
    pool = same_text(2)
    client = AlwaysClient([])
    questions, _, _ = generate_questions(client, pool, 5, new_usage(), random.Random(0))
    assert len(questions) == 5


def test_criterion_1_pool_just_above_count_still_uses_count_times_two_attempts():
    """Six sections, count 5: up to 10 attempts are allowed, so all 10 should be made when every attempt fails."""
    pool = same_text(6)
    client = FakeClient([None] * 10)
    _, attempts, _ = generate_questions(client, pool, 5, new_usage(), random.Random(0))
    assert attempts == 10


# --- Criterion 2: 4 options, one correct letter, explanation, citation; made with a tool call

def test_criterion_2_question_has_four_options_letter_explanation_and_citation():
    question, reason = make_question(FakeClient([GOOD, PICK_B]), SEC_143, new_usage())
    assert reason is None
    assert len(question["options"]) == 4
    assert question["correct"] in "abcd" and len(question["correct"]) == 1
    assert question["explanation"]
    assert question["citation"] == "CTFL 4.0.1, 1.4.3, page 22"


def test_criterion_2_question_is_recorded_with_a_forced_tool_call():
    client = FakeClient([GOOD, PICK_B])
    make_question(client, SEC_143, new_usage())
    request = client.requests[0]
    assert request["model"] == MODEL
    assert request["tool_choice"] == {"type": "tool", "name": TOOL_NAME}


# --- Criterion 3: wrong option count, repeated options, bad letter, empty text are rejected

@pytest.mark.parametrize("raw", [
    bad(options=["A", "B", "C"]),
    bad(options=["A", "B", "C", "D", "E"]),
    bad(options=["Same", "Same", "C", "D"]),
    bad(correct="e"),
    bad(question=""),
    bad(explanation="   "),
], ids=["three-options", "five-options", "repeated-options", "letter-e", "empty-question", "empty-explanation"])
def test_criterion_3_bad_format_is_rejected_and_not_shown(raw):
    question, reason = make_question(FakeClient([raw]), SEC_143, new_usage())
    assert question is None
    assert reason == "format"


# --- Criterion 4: evidence is a 5-40 word quote found in the section (case and spaces ignored)

def test_criterion_4_quote_not_in_section_is_rejected():
    raw = bad(evidence="A test oracle is a tool that finds every defect in the system under test.")
    assert make_question(FakeClient([raw]), SEC_143, new_usage()) == (None, "evidence")


def test_criterion_4_quote_matches_ignoring_case_and_extra_spaces():
    raw = bad(evidence="a   TEST oracle is a source of information for determining the expected result")
    question, reason = make_question(FakeClient([raw, PICK_B]), SEC_143, new_usage())
    assert reason is None and question is not None


@pytest.mark.parametrize("words, accepted", [(4, False), (5, True), (40, True), (41, False)])
def test_criterion_4_quote_length_is_five_to_forty_words(words, accepted):
    section = {**SEC_143, "text": " ".join(f"w{n}" for n in range(60))}
    raw = bad(evidence=" ".join(f"w{n}" for n in range(words)))
    _, reason = make_question(FakeClient([raw, PICK_B]), section, new_usage())
    assert (reason is None) is accepted


# --- Criterion 5: the chooser answers from the section alone; a different letter rejects

def test_criterion_5_chooser_agreement_keeps_the_question():
    question, reason = make_question(FakeClient([GOOD, PICK_B]), SEC_143, new_usage())
    assert reason is None and question is not None


def test_criterion_5_chooser_disagreement_rejects_the_question():
    assert make_question(FakeClient([GOOD, PICK_A]), SEC_143, new_usage()) == (None, "self-check")


def test_criterion_5_chooser_sees_only_the_section_and_the_question():
    client = FakeClient([GOOD, PICK_B])
    make_question(client, SEC_143, new_usage())
    chooser_text = client.requests[1]["messages"][0]["content"]
    assert SEC_143["text"] in chooser_text
    assert GOOD["explanation"] not in chooser_text
    assert GOOD["evidence"] in chooser_text  # the evidence sentence is in the section, so it is allowed


# --- Criterion 6: up to count x 2 attempts, then shows the questions and the reject counts

def test_criterion_6_makes_at_most_count_times_two_attempts():
    client = FakeClient([None] * 10)
    questions, attempts, rejects = generate_questions(client, ALL_CHUNKS, 2, new_usage(), random.Random(0))
    assert questions == [] and attempts == 4 and len(client.requests) == 4


def test_criterion_6_run_says_how_many_were_rejected_and_why(tmp_path, capsys):
    """Three CTFL sections, count 2, 4 attempts allowed.

    Attempt 1 fails format, attempt 2 fails self-check, attempt 3 passes, attempt 4 fails format.
    The run stops at 4 attempts with one question, so it shows 1 question and the reject counts.
    """
    chunks = write_chunks(tmp_path / "chunks.jsonl", same_text(3))
    client = FakeClient([bad(correct="e"), GOOD, PICK_A, GOOD, PICK_B, bad(correct="e")])
    code = main(["--cert", "CTFL", "--count", "2"], client=client, chunks_path=chunks,
                input_fn=FakeInput(["b"]), rng=random.Random(0))
    out = capsys.readouterr().out
    assert code == 0
    assert len(client.requests) == 6  # 4 generation attempts, plus 2 self-checks
    assert "rejected 3 of 4 attempts: 2 format, 1 self-check" in out
    assert "Score: 1/1" in out


# --- Criterion 7: interactive; one question at a time, code grades, score at end

def test_criterion_7_shows_result_explanation_evidence_and_citation_then_score(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", same_text(2))
    client = FakeClient([GOOD, PICK_B, GOOD, PICK_B])
    typed = FakeInput(["b", "a"])
    code = main(["--cert", "CTFL", "--count", "2"], client=client, chunks_path=chunks,
                input_fn=typed, rng=random.Random(0))
    out = capsys.readouterr().out
    assert code == 0
    assert out.count("Right.") == 1 and "Wrong. The answer is b." in out
    assert "Explanation:" in out and "Evidence:" in out and "Citation: CTFL 4.0.1, 1.4." in out
    assert "Score: 1/2" in out


def test_criterion_7_grading_is_by_code_not_by_claude(tmp_path, capsys):
    """Only the generation and self-check calls go to Claude; no call is made to grade a typed letter."""
    chunks = write_chunks(tmp_path / "chunks.jsonl", [SEC_143])
    client = FakeClient([GOOD, PICK_B])
    main(["--cert", "CTFL", "--count", "1"], client=client, chunks_path=chunks,
         input_fn=FakeInput(["b"]), rng=random.Random(0))
    assert len(client.requests) == 2  # generate + self-check, nothing after the user answers


# --- Criterion 8: bad cert and chapter with no sections give a clear error and exit code 1

def test_criterion_8_bad_cert_gives_error_and_exit_code_1(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", ALL_CHUNKS)
    code = main(["--cert", "NOPE"], client=FakeClient([]), chunks_path=chunks, input_fn=FakeInput([]))
    assert code == 1
    assert "unknown cert" in capsys.readouterr().err


def test_criterion_8_chapter_with_no_sections_gives_error_and_exit_code_1(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", ALL_CHUNKS)
    code = main(["--cert", "CTFL", "--chapter", "9"], client=FakeClient([]), chunks_path=chunks,
                input_fn=FakeInput([]))
    assert code == 1
    assert "no CTFL sections in chapter 9" in capsys.readouterr().err


def test_criterion_8_select_sections_returns_nothing_for_unknown_chapter():
    assert select_sections(ALL_CHUNKS, "CTFL", 9) == []


# --- Criterion 9: prints the total cost from response.usage

def test_criterion_9_prints_cost_after_a_normal_run(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", [SEC_143])
    main(["--cert", "CTFL", "--count", "1"], client=FakeClient([GOOD, PICK_B]), chunks_path=chunks,
         input_fn=FakeInput(["b"]), rng=random.Random(0))
    assert "cost: $" in capsys.readouterr().out


def test_criterion_9_prints_cost_even_when_no_question_passes(tmp_path, capsys):
    """Money is spent on the attempts even if none passes, so the total cost should still print."""
    chunks = write_chunks(tmp_path / "chunks.jsonl", [SEC_143])
    main(["--cert", "CTFL", "--count", "1"], client=FakeClient([None, None]), chunks_path=chunks,
         input_fn=FakeInput([]), rng=random.Random(0))
    assert "cost:" in capsys.readouterr().out


class BigUsageClient(AlwaysClient):
    """Like AlwaysClient, but each call reports one million input tokens and no output tokens."""

    def create(self, **kwargs):
        """Return the usual reply with a one-million-token input count."""
        response = super().create(**kwargs)
        response.usage.input_tokens = 1_000_000
        response.usage.output_tokens = 0
        return response


def test_criterion_9_cost_uses_the_prices_in_exam_check(tmp_path, capsys):
    """One question = 2 calls (write + self-check), 1M input tokens each, at $0.10 per MTok input = $0.2000."""
    chunks = write_chunks(tmp_path / "chunks.jsonl", [SEC_143])
    main(["--cert", "CTFL", "--count", "1"], client=BigUsageClient([]), chunks_path=chunks,
         input_fn=FakeInput(["b"]), rng=random.Random(0))
    assert "cost: $0.2000" in capsys.readouterr().out


# --- Criterion 10: unit tests use a fake client and fake input; one paid test exists

def test_criterion_10_unit_tests_have_one_paid_test_for_real_questions():
    text = (REPO / "tests" / "unit" / "test_quiz.py").read_text(encoding="utf-8")
    assert text.count("@pytest.mark.paid") == 1
    assert "test_two_real_ctfl_questions_pass_the_checks" in text


def test_criterion_10_unit_tests_cover_an_evidence_quote_not_in_the_section():
    text = (REPO / "tests" / "unit" / "test_quiz.py").read_text(encoding="utf-8")
    assert "def test_evidence_not_in_section_is_rejected" in text


# --- Edge cases the story implies

def test_edge_missing_chunks_file_gives_error_and_exit_code_1(tmp_path, capsys):
    code = main(["--cert", "CTFL"], client=FakeClient([]), chunks_path=tmp_path / "missing.jsonl",
                input_fn=FakeInput([]))
    assert code == 1
    assert "not found" in capsys.readouterr().err


def test_edge_count_below_one_gives_error_and_exit_code_1(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", [SEC_143])
    code = main(["--cert", "CTFL", "--count", "0"], client=FakeClient([]), chunks_path=chunks,
                input_fn=FakeInput([]))
    assert code == 1
    assert "--count must be 1 or more" in capsys.readouterr().err


def test_edge_invalid_letter_is_asked_again_and_not_counted(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", [SEC_143])
    code = main(["--cert", "CTFL", "--count", "1"], client=FakeClient([GOOD, PICK_B]), chunks_path=chunks,
                input_fn=FakeInput(["z", "B"]), rng=random.Random(0))
    out = capsys.readouterr().out
    assert code == 0
    assert "Please type a, b, c or d." in out
    assert "Score: 1/1" in out


def test_edge_input_ends_mid_quiz_stops_with_exit_code_1_and_still_prints_cost(tmp_path, capsys):
    chunks = write_chunks(tmp_path / "chunks.jsonl", same_text(2))
    code = main(["--cert", "CTFL", "--count", "2"], client=FakeClient([GOOD, PICK_B, GOOD, PICK_B]),
                chunks_path=chunks, input_fn=FakeInput([]), rng=random.Random(0))
    captured = capsys.readouterr()
    assert code == 1
    assert "quiz stopped early" in captured.err
    assert "cost:" in captured.out
