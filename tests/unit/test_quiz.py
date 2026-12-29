"""Unit tests for app/quiz.py. A fake client and fake input stand in for the API and the user."""

import json
import random
from types import SimpleNamespace

import anthropic
import pytest

from app.answer import MODEL
from app.quiz import (
    HELD_OUT_EXAMS,
    attempt_order,
    build_request,
    format_rejects,
    generate_questions,
    is_copy,
    main,
    make_question,
    quotes_section,
    select_sections,
    style_pool,
    well_formed,
)
from app.exam_check import new_usage

CHUNKS = [
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "1.4.3", "title": "Test oracles",
     "page": 22, "text": "A test oracle is a source of information for determining the expected result."},
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2", "title": "Black-box techniques",
     "page": 40, "text": "Black-box techniques derive tests from the specification of the system under test."},
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2.1", "title": "Equivalence partitioning",
     "page": 41, "text": "Equivalence partitioning divides input data into partitions that are expected to behave alike."},
    {"cert": "CT-AI", "syllabus_version": "2.0", "section": "2.1", "title": "AI oracles",
     "page": 10, "text": "An oracle for an AI system may be hard to define."},
]
SECTION = CHUNKS[0]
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

    A reply is a dict (the tool input), an Exception (raised), or None (no tool call).
    The block name follows the tool the request asked for.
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
        usage = SimpleNamespace(input_tokens=100, output_tokens=10, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        if reply is None:
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="no")], usage=usage)
        tool = kwargs["tools"][0]["name"]
        return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name=tool, input=reply)], usage=usage)


class FakeInput:
    """Stands in for input(). Returns the scripted lines in order and records the prompts."""

    def __init__(self, lines):
        self.lines = list(lines)
        self.prompts = []

    def __call__(self, prompt=""):
        """Return the next scripted line."""
        self.prompts.append(prompt)
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


@pytest.fixture
def chunks_file(tmp_path):
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in CHUNKS) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def one_section_file(tmp_path):
    """A chunks file whose only CTFL section is SECTION (listed twice), so scripted replies line up."""
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in [SECTION, SECTION]) + "\n", encoding="utf-8")
    return path


def test_request_uses_haiku_cached_instructions_forced_tool_and_one_section():
    request = build_request(SECTION)
    assert request["model"] == MODEL == "claude-haiku-5-5"
    assert request["max_tokens"] == 1024
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert request["tool_choice"] == {"type": "tool", "name": "record_question"}
    text = request["messages"][0]["content"]
    assert "1.4.3" in text and "CT-AI" not in text


def test_select_sections_filters_by_cert_and_chapter():
    assert [c["section"] for c in select_sections(CHUNKS, "CTFL", None)] == ["1.4.3", "4.2", "4.2.1"]
    assert [c["section"] for c in select_sections(CHUNKS, "CTFL", 4)] == ["4.2", "4.2.1"]
    assert select_sections(CHUNKS, "CTFL", 9) == []


def test_well_formed_accepts_the_good_question():
    assert well_formed(GOOD) is True


@pytest.mark.parametrize("change", [
    {"options": ["A", "B", "C"]},
    {"options": ["A", "B", "C", "D", "E"]},
    {"options": ["Same", "same ", "C", "D"]},
    {"options": ["", "B", "C", "D"]},
    {"correct": "e"},
    {"correct": "B"},
    {"question": "   "},
    {"explanation": ""},
])
def test_bad_format_is_rejected(change):
    assert well_formed({**GOOD, **change}) is False


def test_evidence_in_section_is_accepted_ignoring_case_and_spaces():
    raw = {**GOOD, "evidence": "a  TEST oracle is a source of information   for determining the expected result"}
    assert quotes_section(raw, SECTION) is True


def test_evidence_not_in_section_is_rejected():
    raw = {**GOOD, "evidence": "A test oracle is a tool that finds every defect in the system under test."}
    assert quotes_section(raw, SECTION) is False


@pytest.mark.parametrize("quote, accepted", [
    ("test oracle is a", False),  # 4 words: too short
    ("test oracle is a source", True),  # 5 words: the minimum
])
def test_evidence_length_limits(quote, accepted):
    assert quotes_section({**GOOD, "evidence": quote}, SECTION) is accepted


def test_evidence_over_forty_words_is_rejected():
    long_section = {**SECTION, "text": " ".join(f"word{n}" for n in range(60))}
    raw = {**GOOD, "evidence": " ".join(f"word{n}" for n in range(41))}
    assert quotes_section(raw, long_section) is False


def test_question_passes_when_chooser_agrees(chunks_file):
    client = FakeClient([GOOD, PICK_B])
    question, reason = make_question(client, SECTION, new_usage())
    assert reason is None
    assert question["correct"] == "b"
    assert question["citation"] == "CTFL 4.0.1, 1.4.3, page 22"
    assert question["evidence"] == GOOD["evidence"]


def test_question_rejected_when_chooser_disagrees():
    client = FakeClient([GOOD, PICK_A])
    assert make_question(client, SECTION, new_usage()) == (None, "self-check")


def test_chooser_sees_only_the_question_and_its_section():
    client = FakeClient([GOOD, PICK_B])
    make_question(client, SECTION, new_usage())
    chooser_text = client.requests[1]["messages"][0]["content"]
    assert "A test oracle is a source" in chooser_text
    assert "explanation" not in chooser_text.lower()
    assert "correct" not in chooser_text.lower()


def test_no_tool_call_is_a_format_reject():
    assert make_question(FakeClient([None]), SECTION, new_usage()) == (None, "format")


def test_api_error_is_reported_as_a_reject():
    error = anthropic.APIConnectionError(request=SimpleNamespace())
    assert make_question(FakeClient([error]), SECTION, new_usage()) == (None, "API error")


def test_evidence_reject_skips_the_self_check():
    bad = {**GOOD, "evidence": "not in the section at all, sorry about that friend"}
    client = FakeClient([bad])
    assert make_question(client, SECTION, new_usage()) == (None, "evidence")
    assert len(client.requests) == 1


def test_generation_stops_at_count_and_counts_rejects():
    bad = {**GOOD, "correct": "e"}
    client = FakeClient([bad, GOOD, PICK_B, GOOD, PICK_B, GOOD, PICK_B])
    questions, attempts, rejects = generate_questions(client, [SECTION] * 5, 2, new_usage(), random.Random(0))
    assert len(questions) == 2
    assert rejects == ["format"]
    assert attempts == 3


def test_generation_makes_at_most_count_times_two_attempts():
    client = FakeClient([None] * 10)
    questions, attempts, rejects = generate_questions(client, CHUNKS, 2, new_usage(), random.Random(0))
    assert questions == []
    assert attempts == 4
    assert len(client.requests) == 4


def test_format_rejects_says_how_many_and_why():
    assert format_rejects(6, []) == "rejected 0 of 6 attempts"
    assert format_rejects(6, ["format", "evidence", "format"]) == \
        "rejected 3 of 6 attempts: 2 format, 1 evidence"


def test_bad_cert_is_an_error(chunks_file, capsys):
    code = main(["--cert", "NOPE"], client=FakeClient([]), chunks_path=chunks_file, input_fn=FakeInput([]))
    assert code == 1
    assert "unknown cert" in capsys.readouterr().err


def test_chapter_with_no_sections_is_an_error(chunks_file, capsys):
    code = main(["--cert", "CTFL", "--chapter", "9"], client=FakeClient([]),
                chunks_path=chunks_file, input_fn=FakeInput([]))
    assert code == 1
    assert "no CTFL sections in chapter 9" in capsys.readouterr().err


def test_count_below_one_is_an_error(chunks_file, capsys):
    code = main(["--cert", "CTFL", "--count", "0"], client=FakeClient([]),
                chunks_path=chunks_file, input_fn=FakeInput([]))
    assert code == 1


def test_main_runs_the_quiz_and_grades_by_code(one_section_file, capsys):
    client = FakeClient([GOOD, PICK_B, GOOD, PICK_B])
    typed = FakeInput(["b", "a"])
    code = main(["--cert", "CTFL", "--count", "2"], client=client, chunks_path=one_section_file,
                input_fn=typed, rng=random.Random(1))
    out = capsys.readouterr().out
    assert code == 0
    assert out.count("Right.") == 1 and out.count("Wrong. The answer is b.") == 1
    assert "Score: 1/2" in out
    assert 'Evidence: "A test oracle is a source' in out
    assert "Citation: CTFL 4.0.1" in out
    assert "Explanation: The syllabus defines" in out
    assert "cost: $" in out


def test_invalid_letter_is_asked_again(one_section_file, capsys):
    client = FakeClient([GOOD, PICK_B])
    typed = FakeInput(["z", " B "])
    code = main(["--cert", "CTFL", "--count", "1"], client=client, chunks_path=one_section_file,
                input_fn=typed, rng=random.Random(1))
    out = capsys.readouterr().out
    assert code == 0
    assert "Please type a, b, c or d." in out
    assert "Score: 1/1" in out


def test_no_question_passing_is_an_error(one_section_file, capsys):
    client = FakeClient([None] * 4)
    code = main(["--cert", "CTFL", "--count", "2"], client=client, chunks_path=one_section_file,
                input_fn=FakeInput([]), rng=random.Random(1))
    captured = capsys.readouterr()
    assert code == 1
    assert "rejected 4 of 4 attempts: 4 format" in captured.out
    assert "no question passed" in captured.err


def test_missing_chunks_file_is_an_error(tmp_path, capsys):
    code = main(["--cert", "CTFL"], client=FakeClient([]), chunks_path=tmp_path / "missing.jsonl",
                input_fn=FakeInput([]))
    assert code == 1
    assert "app.download" in capsys.readouterr().err


def test_small_pool_is_reused_so_count_questions_are_still_made():
    """Two sections but count 5: attempts reuse the pool, so 5 questions can still pass."""
    two_sections = [SECTION, dict(SECTION, section="1.4.4")]
    client = FakeClient([GOOD, PICK_B] * 5)
    questions, attempts, rejects = generate_questions(client, two_sections, 5, new_usage(), random.Random(0))
    assert len(questions) == 5 and attempts == 5 and rejects == []


def test_pool_just_above_count_still_makes_count_times_two_attempts():
    """Six sections, count 5: all 10 attempts are made, so two rejects still leave 4+ questions possible."""
    pool = [dict(SECTION, section=f"1.4.{n}") for n in range(6)]
    client = FakeClient([None] * 10)
    _, attempts, rejects = generate_questions(client, pool, 5, new_usage(), random.Random(0))
    assert attempts == 10 and len(rejects) == 10


def test_each_section_comes_up_once_before_any_repeats():
    pool = [dict(SECTION, section=f"1.4.{n}") for n in range(3)]
    order = attempt_order(pool, 2, random.Random(3))
    assert len(order) == 4
    assert sorted(s["section"] for s in order[:3]) == ["1.4.0", "1.4.1", "1.4.2"]


def test_reused_section_is_sent_with_the_questions_already_made_from_it():
    client = FakeClient([GOOD, PICK_B, GOOD, PICK_B])
    generate_questions(client, [SECTION], 2, new_usage(), random.Random(0))
    first, second = client.requests[0], client.requests[2]
    assert "already made" not in first["messages"][0]["content"]
    assert "What is a test oracle?" in second["messages"][0]["content"]
    assert "already made" in second["messages"][0]["content"]


def test_rejected_questions_are_not_sent_back_as_already_made():
    bad = {**GOOD, "correct": "e"}
    client = FakeClient([bad, GOOD, PICK_B, GOOD, PICK_B])
    generate_questions(client, [SECTION], 2, new_usage(), random.Random(0))
    assert "already made" not in client.requests[1]["messages"][0]["content"]
    assert "already made" in client.requests[3]["messages"][0]["content"]


def test_empty_pool_makes_no_attempts():
    client = FakeClient([])
    assert generate_questions(client, [], 2, new_usage(), random.Random(0)) == ([], 0, [])
    assert client.requests == []


def test_cost_is_printed_when_no_question_passes(one_section_file, capsys):
    client = FakeClient([None] * 2)  # --count 1 makes 2 attempts
    main(["--cert", "CTFL", "--count", "1"], client=client, chunks_path=one_section_file,
         input_fn=FakeInput([]), rng=random.Random(1))
    assert "cost: " in capsys.readouterr().out


def test_cost_is_printed_when_the_quiz_stops_early(one_section_file, capsys):
    client = FakeClient([GOOD, PICK_B])
    code = main(["--cert", "CTFL", "--count", "1"], client=client, chunks_path=one_section_file,
                input_fn=FakeInput([]), rng=random.Random(1))
    captured = capsys.readouterr()
    assert code == 1
    assert "quiz stopped early" in captured.err
    assert "cost: " in captured.out


class RecordingClient:
    """Passes every call to the real client and keeps the requests, so a paid test can inspect them."""

    def __init__(self, real):
        self.real = real
        self.requests = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        """Record the request, then send it to the real API."""
        self.requests.append(kwargs)
        return self.real.messages.create(**kwargs)


@pytest.mark.paid
def test_two_real_ctfl_questions_pass_the_checks_and_never_use_held_out_style(tmp_path):
    """Calls the real API for 2 CTFL questions. Needs data/processed/chunks.jsonl and exams.jsonl.

    Also checks that no style example from a held-out exam (ctfl-exam-d) was sent.
    """
    from app.answer import make_client
    from app.exam_check import EXAMS_PATH, load_questions
    from app.quiz import select_sections as pick_pool
    from app.search import CHUNKS_PATH, load_chunks

    if not CHUNKS_PATH.exists():
        pytest.skip("needs data/processed/chunks.jsonl")
    pool = pick_pool(load_chunks(), "CTFL", None)
    style = style_pool(EXAMS_PATH, "CTFL") if EXAMS_PATH.exists() else []
    held_out = [row["question"] for row in load_questions(EXAMS_PATH) if row["exam_id"] in HELD_OUT_EXAMS] \
        if EXAMS_PATH.exists() else []
    recorder = RecordingClient(make_client())
    usage = new_usage()
    questions, _, _ = generate_questions(recorder, pool, 2, usage, None, style)
    assert questions, "no question passed the checks"
    for question in questions:
        assert len(question["options"]) == 4 and len(set(question["options"])) == 4
        assert question["correct"] in "abcd"
        assert question["citation"].startswith("CTFL ")
    assert usage["input_tokens"] > 0
    for request in recorder.requests:
        style_block = request["messages"][0]["content"].split("Section:")[0]
        assert not any(text in style_block for text in held_out)


def sample_row(exam_id, number, question, pick=1, cert="CTFL"):
    """Return a made-up sample exam row with fixed options. Its answer is never sent to Claude."""
    return {"exam_id": exam_id, "cert": cert, "number": number, "question": question,
            "options": {"a": "One", "b": "Two", "c": "Three", "d": "Four"}, "pick": pick, "correct": ["b"]}


STYLE_ROWS = [
    sample_row("ctfl-exam-a", 1, "Style one: which option is right?"),
    sample_row("ctfl-exam-a", 2, "Style two: which option is right?"),
    sample_row("ctfl-exam-b", 1, "Style three: which option is right?"),
    sample_row("ctfl-exam-a", 3, "Pick two style question?", pick=2),
    sample_row("ctfl-exam-d", 1, "Held out: which option is right?"),
    sample_row("CT-AI", 1, "AI style: which option is right?", cert="CT-AI"),
]


@pytest.fixture
def style_file(tmp_path):
    path = tmp_path / "exams.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in STYLE_ROWS) + "\n", encoding="utf-8")
    return path


def test_held_out_list_is_the_one_constant():
    assert HELD_OUT_EXAMS == {"ctfl-exam-d"}


def test_style_pool_is_pick_one_same_cert_and_not_held_out(style_file):
    pool = style_pool(style_file, "CTFL")
    assert [row["question"] for row in pool] == [
        "Style one: which option is right?", "Style two: which option is right?",
        "Style three: which option is right?"]


def test_question_repeated_from_held_out_exam_is_not_a_style_example(tmp_path):
    rows = [
        sample_row("ctfl-exam-d", 1, "Repeated:  Which option is RIGHT?"),
        sample_row("ctfl-exam-b", 1, "repeated: which option is right?"),
        sample_row("ctfl-exam-c", 1, "Only in exam c: which option is right?"),
        sample_row("ctfl-exam-b", 2, "Only in exam b: which option is right?"),
    ]
    path = tmp_path / "exams.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    pool = style_pool(path, "CTFL")
    assert [row["question"] for row in pool] == [
        "Only in exam c: which option is right?", "Only in exam b: which option is right?"]


def test_style_examples_are_sent_as_text_and_options_only(style_file):
    client = FakeClient([GOOD, PICK_B])
    generate_questions(client, [SECTION], 1, new_usage(), random.Random(0), style_pool(style_file, "CTFL"))
    prompt = client.requests[0]["messages"][0]["content"]
    assert prompt.count("Style ") == 3
    assert "Style one: which option is right?\na) One\nb) Two\nc) Three\nd) Four" in prompt
    assert "Pick two style" not in prompt and "AI style" not in prompt


def test_held_out_exam_is_never_sent_as_a_style_example(style_file):
    client = FakeClient([GOOD, PICK_B] * 3)
    generate_questions(client, [SECTION], 3, new_usage(), random.Random(0), style_pool(style_file, "CTFL"))
    for request in client.requests:
        assert "Held out" not in request["messages"][0]["content"]


def test_instructions_tell_claude_to_copy_style_only():
    assert "copy only their style" in build_request(SECTION)["system"][0]["text"]


def test_no_style_examples_means_no_sample_block():
    assert "Sample exam questions" not in build_request(SECTION, None, [])["messages"][0]["content"]


def test_question_copied_from_a_style_example_is_rejected(style_file):
    copy = {**GOOD, "question": "Style one: which option is right?"}
    client = FakeClient([copy])
    examples = style_pool(style_file, "CTFL")[:1]
    assert make_question(client, SECTION, new_usage(), None, examples) == (None, "copy")
    assert len(client.requests) == 1


def test_copy_check_uses_a_difflib_ratio_above_80_percent():
    example = [sample_row("ctfl-exam-a", 1, "Which statement about test oracles is true in this syllabus?")]
    near = {**GOOD, "question": "Which statement about test oracles is true in this syllabus, please?"}
    other = {**GOOD, "question": "What does equivalence partitioning divide the input data into?"}
    assert is_copy(near, example) is True
    assert is_copy(other, example) is False
    assert is_copy(GOOD, []) is False


def test_copy_reject_is_counted_in_the_reasons(style_file):
    copy = {**GOOD, "question": "Style two: which option is right?"}
    client = FakeClient([copy, GOOD, PICK_B])
    questions, attempts, rejects = generate_questions(client, [SECTION], 1, new_usage(), random.Random(0),
                                                      style_pool(style_file, "CTFL"))
    assert len(questions) == 1 and rejects == ["copy"] and attempts == 2
    assert format_rejects(attempts, rejects) == "rejected 1 of 2 attempts: 1 copy"


def test_missing_exams_file_warns_once_and_still_makes_questions(one_section_file, tmp_path, capsys):
    client = FakeClient([GOOD, PICK_B, GOOD, PICK_B])
    code = main(["--cert", "CTFL", "--count", "2"], client=client, chunks_path=one_section_file,
                input_fn=FakeInput(["b", "b"]), rng=random.Random(1), exams_path=tmp_path / "missing.jsonl")
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err.count("warning") == 1
    assert "Sample exam questions" not in client.requests[0]["messages"][0]["content"]


