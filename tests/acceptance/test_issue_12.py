"""Acceptance tests for issue #12: the official sample quiz and exam-style generated questions.

One test per acceptance criterion (1-13), named after it. The exam rows are made up and
written to a temporary exams.jsonl. Fake input stands in for the user and fake clients
stand in for the Anthropic API, so no test calls the real API.
Criterion 13's paid test lives in tests/unit/test_quiz.py and needs real API access.
"""

import json
import random
import re
from pathlib import Path
from types import SimpleNamespace

from app.quiz import HELD_OUT_EXAMS, TOOL_NAME, INSTRUCTIONS, main

REPO = Path(__file__).resolve().parents[2]

SEC_143 = {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "1.4.3", "title": "Test oracles",
           "page": 22, "text": "A test oracle is a source of information for determining the expected result."}

GOOD = {
    "question": "What is a test oracle?",
    "options": ["A tester", "A source of information for determining the expected result", "A defect", "A tool"],
    "correct": "b",
    "explanation": "The syllabus defines a test oracle as a source of expected results.",
    "evidence": "A test oracle is a source of information for determining the expected result.",
}
BAD_EVIDENCE = {**GOOD, "evidence": "Test oracles are always automated tools written by the vendor."}
PICK_B = {"picked": ["b"], "cited_sections": [1]}
PICK_A = {"picked": ["a"], "cited_sections": [1]}


def row(exam_id, number, question, options, correct, pick=1, cert="CTFL"):
    """Return one made-up exams.jsonl row. Options are given in letter order a, b, c, ..."""
    return {"exam_id": exam_id, "cert": cert, "number": number, "question": question,
            "options": dict(zip("abcde", options)), "pick": pick, "correct": sorted(correct)}


DEFAULT_ROWS = [
    row("ctfl-exam-a", 3, "Made-up question three?", ["w1", "w2", "w3", "w4"], ["b"]),
    row("ctfl-exam-a", 1, "Made-up question one?", ["one", "two", "three", "four"], ["a"]),
    row("ctfl-exam-a", 2, "Made-up question two?", ["alpha", "beta", "gamma", "delta"], ["a", "c"], pick=2),
    row("ctfl-exam-a", 4, "Made-up question four?", ["p", "q", "r", "s"], ["d"]),
    row("ctfl-exam-b", 1, "Made-up question from exam b?", ["x", "y", "z", "v"], ["c"]),
]


def write_rows(path: Path, rows: list[dict]) -> Path:
    """Write made-up rows as exams.jsonl at path and return the path."""
    path.write_text("".join(json.dumps(item) + "\n" for item in rows), encoding="utf-8")
    return path


class Typed:
    """Fake user input. Returns the scripted answers in order, then raises then (EOF by default)."""

    def __init__(self, answers, then=None):
        self.answers = list(answers)
        self.then = then
        self.prompts = []

    def __call__(self, prompt=""):
        """Return the next scripted answer, or raise the stop exception when none are left."""
        self.prompts.append(prompt)
        if self.answers:
            return self.answers.pop(0)
        raise self.then if self.then is not None else EOFError()


class NoCallClient:
    """Fake Anthropic client that fails the test if anything calls Claude."""

    def __init__(self):
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        """Fail: exam mode must not call Claude."""
        raise AssertionError("Claude was called, but exam mode must not call it")


class QuestionClient:
    """Fake Anthropic client with one reply queue per tool: questions and self-check choices.

    Each reply is a dict (the tool input). Calls are recorded in requests.
    """

    def __init__(self, questions, choices):
        self.queues = {TOOL_NAME: list(questions), "record_choice": list(choices)}
        self.requests = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        """Record the request and return the next scripted reply for its tool."""
        self.requests.append(kwargs)
        tool = kwargs["tools"][0]["name"]
        if not self.queues[tool]:
            raise AssertionError(f"no scripted reply left for {tool}")
        reply = self.queues[tool].pop(0)
        usage = SimpleNamespace(input_tokens=100, output_tokens=10,
                                cache_creation_input_tokens=0, cache_read_input_tokens=0)
        block = SimpleNamespace(type="tool_use", name=tool, input=reply)
        return SimpleNamespace(content=[block], usage=usage)

    def prompts(self, tool=TOOL_NAME):
        """Return the user message text of each recorded request for one tool."""
        return [request["messages"][0]["content"] for request in self.requests
                if request["tools"][0]["name"] == tool]


def write_chunks(path: Path) -> Path:
    """Write the made-up syllabus section the generator draws from (the fake evidence quotes only this one)."""
    path.write_text(json.dumps(SEC_143) + "\n", encoding="utf-8")
    return path


def score_line(out: str) -> str:
    """Return the last printed line that is not the cost line, which is printed after the score."""
    return [line for line in out.splitlines() if not line.startswith("cost:")][-1]


def run(argv, exams_path, input_fn, rng=None, client=None, chunks_path=None):
    """Run the quiz entry point with the fakes and return its exit code."""
    return main(argv, client=client, chunks_path=chunks_path or REPO / "missing-chunks.jsonl",
                input_fn=input_fn, rng=rng, exams_path=exams_path)


def questions_served(out: str) -> list[str]:
    """Return the question texts printed, in the order they were served."""
    return re.findall(r"^Question \d+ of \d+\n(.+)$", out, re.MULTILINE)


def test_1_serves_exam_in_exam_order_with_no_claude_call_and_zero_cost(tmp_path, capsys):
    """Criterion 1: exam mode serves the exam in exam order, calls no Claude, and the cost line says $0.0000."""
    exams = write_rows(tmp_path / "exams.jsonl", DEFAULT_ROWS)
    code = run(["--exam", "ctfl-exam-a"], exams, Typed(["a", "ac", "b", "d"]), client=NoCallClient())
    out = capsys.readouterr().out
    assert code == 0
    assert questions_served(out) == ["Made-up question one?", "Made-up question two?",
                                     "Made-up question three?", "Made-up question four?"]
    assert "cost: $0.0000" in out


def test_1_shuffle_serves_the_same_questions_in_random_order(tmp_path, capsys):
    """Criterion 1: with --shuffle the exam is served in random order, still with no Claude call."""
    rows = [row("ctfl-exam-a", n, f"Made-up shuffle question {n:02d}?", ["w", "x", "y", "z"], ["a"])
            for n in range(1, 21)]
    exams = write_rows(tmp_path / "exams.jsonl", rows)
    code = run(["--exam", "ctfl-exam-a", "--shuffle"], exams, Typed(["a"] * 20),
               rng=random.Random(3), client=NoCallClient())
    served = questions_served(capsys.readouterr().out)
    expected = [item["question"] for item in rows]
    assert code == 0
    assert sorted(served) == sorted(expected)
    assert served != expected


def test_2_no_count_serves_whole_exam_and_larger_count_says_so(tmp_path, capsys):
    """Criterion 2: without --count the whole exam is served; a --count above the exam size serves all and says so."""
    exams = write_rows(tmp_path / "exams.jsonl", DEFAULT_ROWS)
    run(["--exam", "ctfl-exam-a"], exams, Typed(["a", "ac", "b", "d"]), client=NoCallClient())
    whole = capsys.readouterr().out
    assert len(questions_served(whole)) == 4

    run(["--exam", "ctfl-exam-a", "--count", "50"], exams, Typed(["a", "ac", "b", "d"]), client=NoCallClient())
    larger = capsys.readouterr().out
    first_line = larger.splitlines()[0]
    assert "4" in first_line and "all" in first_line
    assert len(questions_served(larger)) == 4


def test_2_count_smaller_than_exam_serves_the_first_questions_in_order(tmp_path, capsys):
    """Criterion 2 (with 1): --count 2 serves the first two questions of the exam, in exam order."""
    exams = write_rows(tmp_path / "exams.jsonl", DEFAULT_ROWS)
    run(["--exam", "ctfl-exam-a", "--count", "2"], exams, Typed(["a", "ac"]), client=NoCallClient())
    assert questions_served(capsys.readouterr().out) == ["Made-up question one?", "Made-up question two?"]


def test_3_select_two_accepts_either_letter_form_in_any_order(tmp_path, capsys):
    """Criterion 3: for a pick-2 question, 'a,c', 'ac', 'c a' and 'c,a' are all right; a wrong pair is wrong."""
    exams = write_rows(tmp_path / "exams.jsonl", [DEFAULT_ROWS[2]])
    for typed in ["a,c", "ac", "c a", "c,a"]:
        run(["--exam", "ctfl-exam-a", "--count", "1"], exams, Typed([typed]), client=NoCallClient())
        out = capsys.readouterr().out
        assert "Right." in out, f"{typed!r} should be right"
    run(["--exam", "ctfl-exam-a", "--count", "1"], exams, Typed(["a,b"]), client=NoCallClient())
    out = capsys.readouterr().out
    assert "Wrong." in out and "The answer is a, c." in out


def test_4_invalid_input_shows_a_hint_and_asks_again_without_counting(tmp_path, capsys):
    """Criterion 4: bad letters or the wrong count show a hint and ask again; they are not answers."""
    exams = write_rows(tmp_path / "exams.jsonl", [DEFAULT_ROWS[2]])
    typed = Typed(["x", "a", "a,b,c", "aa", "a,z", "ac"])
    run(["--exam", "ctfl-exam-a", "--count", "1"], exams, typed, client=NoCallClient())
    out = capsys.readouterr().out
    assert out.count("Please type two different letters") == 5
    assert "Right." in out
    assert "1/1 right" in out


def test_4_pick_one_rejects_two_letters_and_unknown_options(tmp_path, capsys):
    """Criterion 4: for a pick-1 question, 'ab', an empty line and a letter that is not an option all give a hint."""
    exams = write_rows(tmp_path / "exams.jsonl", [DEFAULT_ROWS[0]])
    run(["--exam", "ctfl-exam-a", "--count", "1"], exams, Typed(["ab", "", "9", "e", "b"]), client=NoCallClient())
    out = capsys.readouterr().out
    assert out.count("Please type one letter") == 4
    assert "Right." in out and "1/1 right" in out


def test_5_shows_right_or_wrong_with_official_letters_and_pass_at_65_percent(tmp_path, capsys):
    """Criterion 5: each answer shows right or wrong with the official letter; 13 of 20 (65%) is PASS."""
    rows = [row("ctfl-exam-a", n, f"Made-up pass question {n:02d}?", ["w", "x", "y", "z"], ["a"])
            for n in range(1, 21)]
    exams = write_rows(tmp_path / "exams.jsonl", rows)
    run(["--exam", "ctfl-exam-a"], exams, Typed(["a"] * 13 + ["b"] * 7), client=NoCallClient())
    out = capsys.readouterr().out
    assert out.count("Right.") == 13
    assert out.count("Wrong. The answer is a.") == 7
    assert score_line(out).endswith("PASS")
    assert "13/20 right" in score_line(out)


def test_5_twelve_of_twenty_is_fail(tmp_path, capsys):
    """Criterion 5: 12 of 20 (60%) is below 65% and prints FAIL."""
    rows = [row("ctfl-exam-a", n, f"Made-up fail question {n:02d}?", ["w", "x", "y", "z"], ["a"])
            for n in range(1, 21)]
    exams = write_rows(tmp_path / "exams.jsonl", rows)
    run(["--exam", "ctfl-exam-a"], exams, Typed(["a"] * 12 + ["b"] * 8), client=NoCallClient())
    last = score_line(capsys.readouterr().out)
    assert "12/20 right" in last and last.endswith("FAIL")


def test_6_unknown_exam_id_lists_valid_ids_and_exits_1(tmp_path, capsys):
    """Criterion 6: an unknown exam id gives an error listing the valid ids, exit code 1, and asks no question."""
    exams = write_rows(tmp_path / "exams.jsonl", DEFAULT_ROWS)
    typed = Typed([])
    code = run(["--exam", "ctfl-exam-z"], exams, typed, client=NoCallClient())
    captured = capsys.readouterr()
    assert code == 1
    assert "ctfl-exam-a" in captured.err and "ctfl-exam-b" in captured.err
    assert typed.prompts == []


def test_6_missing_exams_file_gives_a_clear_error_and_exits_1(tmp_path, capsys):
    """Criterion 6: a missing exams.jsonl gives a clear error naming the file, exit code 1."""
    code = run(["--exam", "ctfl-exam-a"], tmp_path / "exams.jsonl", Typed([]), client=NoCallClient())
    captured = capsys.readouterr()
    assert code == 1
    assert "exams.jsonl not found" in captured.err


def test_6_exam_and_cert_together_is_an_error(tmp_path, capsys):
    """Criterion 6: --exam and --cert together is an error with exit code 1, and nothing is served."""
    exams = write_rows(tmp_path / "exams.jsonl", DEFAULT_ROWS)
    typed = Typed([])
    code = run(["--exam", "ctfl-exam-a", "--cert", "CTFL"], exams, typed, client=NoCallClient())
    captured = capsys.readouterr()
    assert code == 1
    assert "not both" in captured.err
    assert typed.prompts == [] and captured.out == ""


def test_7_quitting_at_end_of_input_prints_score_so_far(tmp_path, capsys):
    """Criterion 7: EOF part way through prints the score so far, and exit code 1."""
    exams = write_rows(tmp_path / "exams.jsonl", DEFAULT_ROWS)
    code = run(["--exam", "ctfl-exam-a"], exams, Typed(["a"]), client=NoCallClient())
    out = capsys.readouterr().out
    assert code == 1
    assert score_line(out) == "Score so far: 1/1 right"


def test_7_ctrl_c_prints_score_so_far(tmp_path, capsys):
    """Criterion 7: Ctrl-C part way through prints the score so far."""
    exams = write_rows(tmp_path / "exams.jsonl", DEFAULT_ROWS)
    code = run(["--exam", "ctfl-exam-a"], exams, Typed(["a", "ac"], then=KeyboardInterrupt()),
               client=NoCallClient())
    out = capsys.readouterr().out
    assert code == 1
    assert score_line(out) == "Score so far: 2/2 right"


def test_8_prompt_includes_three_pick_one_sample_questions_without_answers(tmp_path, capsys):
    """Criterion 8: --cert prompts include 3 same-cert pick-1 samples: question text and options only."""
    pick_one = [row("ctfl-exam-a", n, f"Sample style question number {n} about planning a test?",
                    [f"plan option {n}", f"other {n}", f"third {n}", f"fourth {n}"], ["b"])
                for n in range(1, 5)]
    pick_two = row("ctfl-exam-a", 9, "Sample select two question about reviews?",
                   ["rv1", "rv2", "rv3", "rv4"], ["a", "d"], pick=2)
    other_cert = row("ct-ai-exam-a", 1, "Sample AI question about data drift?",
                     ["ai1", "ai2", "ai3", "ai4"], ["c"], cert="CT-AI")
    exams = write_rows(tmp_path / "exams.jsonl", pick_one + [pick_two, other_cert])
    client = QuestionClient([GOOD], [PICK_B])
    code = run(["--cert", "CTFL", "--count", "1"], exams, Typed(["b"]), rng=random.Random(5),
               client=client, chunks_path=write_chunks(tmp_path / "chunks.jsonl"))
    prompt = client.prompts()[0]
    sent = [item for item in pick_one if item["question"] in prompt]
    assert code == 0
    assert len(sent) == 3
    for item in sent:
        assert all(text in prompt for text in item["options"].values())
    assert pick_two["question"] not in prompt
    assert other_cert["question"] not in prompt
    assert "correct" not in prompt.lower()


def test_9_held_out_exam_is_never_sent_as_a_style_example(tmp_path, capsys):
    """Criterion 9: ctfl-exam-d is in HELD_OUT_EXAMS and none of its questions reach the prompt."""
    assert "ctfl-exam-d" in HELD_OUT_EXAMS
    usable = [row("ctfl-exam-a", n, f"Usable style sample {n} about test levels and planning?",
                  ["one", "two", "three", "four"], ["a"]) for n in range(1, 4)]
    held = [row("ctfl-exam-d", n, f"Held out sample {n} about reviews and static testing?",
                ["one", "two", "three", "four"], ["a"]) for n in range(1, 4)]
    exams = write_rows(tmp_path / "exams.jsonl", usable + held)
    client = QuestionClient([GOOD] * 5, [PICK_B] * 5)
    code = run(["--cert", "CTFL", "--count", "5"], exams, Typed(["b"] * 5), rng=random.Random(0),
               client=client, chunks_path=write_chunks(tmp_path / "chunks.jsonl"))
    prompts = client.prompts()
    assert code == 0
    assert len(prompts) == 5
    assert not any(item["question"] in prompt for item in held for prompt in prompts)
    assert any(item["question"] in prompt for item in usable for prompt in prompts)


def test_10_instructions_say_copy_style_only_and_story_5_checks_still_apply(tmp_path, capsys):
    """Criterion 10: the instructions ask for style only, and a style prompt still fails bad evidence and self-check."""
    assert "style" in INSTRUCTIONS.lower()
    assert "section" in INSTRUCTIONS.lower()
    pick_one = [row("ctfl-exam-a", 1, "Style sample about exit criteria and reporting in a project?",
                    ["one", "two", "three", "four"], ["a"])]
    exams = write_rows(tmp_path / "exams.jsonl", pick_one)
    chunks = write_chunks(tmp_path / "chunks.jsonl")

    bad_evidence = QuestionClient([BAD_EVIDENCE, GOOD], [PICK_B])
    run(["--cert", "CTFL", "--count", "1"], exams, Typed(["b"]), rng=random.Random(1),
        client=bad_evidence, chunks_path=chunks)
    assert "rejected 1 of 2 attempts: 1 evidence" in capsys.readouterr().out

    wrong_key = QuestionClient([GOOD, GOOD], [PICK_A, PICK_B])
    run(["--cert", "CTFL", "--count", "1"], exams, Typed(["b"]), rng=random.Random(1),
        client=wrong_key, chunks_path=chunks)
    assert "rejected 1 of 2 attempts: 1 self-check" in capsys.readouterr().out


def test_11_question_copied_from_a_style_example_is_rejected_and_counted(tmp_path, capsys):
    """Criterion 11: a question more than 80% the same as a style example is rejected as a copy and counted."""
    style_text = "Which statement about test oracles is correct in the syllabus?"
    exams = write_rows(tmp_path / "exams.jsonl",
                       [row("ctfl-exam-a", 1, style_text, ["one", "two", "three", "four"], ["a"])])
    copy = {**GOOD, "question": "Which statement about test oracles is correct in this syllabus?"}
    client = QuestionClient([copy, GOOD], [PICK_B])
    code = run(["--cert", "CTFL", "--count", "1"], exams, Typed(["b"]), rng=random.Random(2),
               client=client, chunks_path=write_chunks(tmp_path / "chunks.jsonl"))
    out = capsys.readouterr().out
    assert code == 0
    assert "rejected 1 of 2 attempts: 1 copy" in out
    assert "Score: 1/1" in out


def test_12_missing_exams_file_still_generates_with_one_warning(tmp_path, capsys):
    """Criterion 12: without exams.jsonl the --cert quiz still works, with no style examples and one warning."""
    client = QuestionClient([GOOD], [PICK_B])
    code = run(["--cert", "CTFL", "--count", "1"], tmp_path / "no-exams.jsonl", Typed(["b"]),
               rng=random.Random(4), client=client, chunks_path=write_chunks(tmp_path / "chunks.jsonl"))
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err.count("warning") == 1
    assert "exams.jsonl" in captured.err
    assert "Score: 1/1" in captured.out
    assert "Sample exam questions" not in client.prompts()[0]


def test_13_the_paid_held_out_test_is_marked_paid():
    """Criterion 13: the one real-API test is marked paid and checks that no ctfl-exam-d style text was sent."""
    source = (REPO / "tests" / "unit" / "test_quiz.py").read_text(encoding="utf-8")
    assert re.search(r"@pytest\.mark\.paid\s+def test_\w*held_out\w*", source)
    assert "ctfl-exam-d" in source
