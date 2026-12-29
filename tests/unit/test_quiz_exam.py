"""Unit tests for exam mode in app/quiz.py and app/exam_quiz.py. Made-up rows, a fake input, no API."""

import json
import random

import pytest

from app.exam_quiz import parse_exam_answer, run_exam_quiz
from app.quiz import main

OPTIONS = {"a": "Alpha", "b": "Beta", "c": "Gamma", "d": "Delta"}


def row(exam_id, number, pick, correct, question=None):
    """Return a made-up exam row in the shape app/exams.py writes."""
    return {"exam_id": exam_id, "cert": "CTFL", "number": number,
            "question": question or f"{exam_id} question {number}?",
            "options": dict(OPTIONS), "pick": pick, "correct": correct}


ROWS = [
    row("ctfl-exam-a", 2, 2, ["a", "c"], "Pick two, number two?"),
    row("ctfl-exam-a", 1, 1, ["b"], "One answer, number one?"),
    row("ctfl-exam-a", 3, 1, ["d"], "Third question?"),
    row("ctfl-exam-b", 1, 1, ["c"], "Exam B question?"),
]
TWO = ROWS[0]
ONE = ROWS[1]


class Typed:
    """Stands in for input(). Returns the lines in order. An Exception item is raised instead."""

    def __init__(self, items):
        self.items = list(items)
        self.prompts = []

    def __call__(self, prompt=""):
        """Return the next line, or raise the next exception."""
        self.prompts.append(prompt)
        if not self.items:
            raise EOFError
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.fixture
def exams_file(tmp_path):
    path = tmp_path / "exams.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in ROWS) + "\n", encoding="utf-8")
    return path


def run_main(argv, exams_path, typed=None, rng=None):
    """Run the quiz main with the exams file and a fake input. Return the exit code."""
    return main(argv, client=None, input_fn=typed or Typed([]), rng=rng or random.Random(0),
                exams_path=exams_path)


@pytest.mark.parametrize("typed", ["a,c", "ac", "c,a", "c a", " A, C "])
def test_select_two_is_right_in_any_order_and_spacing(typed):
    assert parse_exam_answer(typed, TWO) == ["a", "c"]


@pytest.mark.parametrize("typed", ["a", "a,c,d", "aa", "a,e", "az", "", "a;c", "abc"])
def test_select_two_rejects_wrong_shapes(typed):
    assert parse_exam_answer(typed, TWO) is None


def test_select_one_takes_one_letter_only():
    assert parse_exam_answer("b", ONE) == ["b"]
    assert parse_exam_answer("ab", ONE) is None


def test_serves_exam_in_exam_order_with_no_claude_call_and_zero_cost(exams_file, capsys):
    typed = Typed(["b", "ca", "d"])
    code = run_main(["--exam", "ctfl-exam-a"], exams_file, typed)
    out = capsys.readouterr().out
    assert code == 0
    assert out.index("One answer, number one?") < out.index("Pick two, number two?") < out.index("Third question?")
    assert "ctfl-exam-a: 3/3 right, 100.0% PASS" in out
    assert "cost: $0.0000" in out


def test_select_two_answer_is_right_only_when_both_letters_match(exams_file, capsys):
    run_main(["--exam", "ctfl-exam-a", "--count", "2"], exams_file, Typed(["b", "a,d"]))
    out = capsys.readouterr().out
    assert out.count("Right.") == 1
    assert "Wrong. The answer is a, c." in out


def test_wrong_letter_count_gets_a_hint_and_does_not_count(exams_file, capsys):
    typed = Typed(["b", "a", "a,c"])  # the single 'a' is the wrong count for a Select TWO question
    run_main(["--exam", "ctfl-exam-a", "--count", "2"], exams_file, typed)
    out = capsys.readouterr().out
    assert "Please type two different letters from a, b, c, d (for example a,c)." in out
    assert "ctfl-exam-a: 2/2 right" in out


@pytest.mark.parametrize("bad", ["z", "aa", "a,c,d", "a,e", ""])
def test_invalid_answers_are_asked_again_and_not_counted(exams_file, capsys, bad):
    typed = Typed(["b", bad, "ac", "d"])
    code = run_main(["--exam", "ctfl-exam-a"], exams_file, typed)
    out = capsys.readouterr().out
    assert code == 0
    assert out.count("Question 2 of 3") == 1
    assert "Please type" in out
    assert "ctfl-exam-a: 3/3 right" in out


def test_one_answer_outside_the_options_gets_a_hint(exams_file, capsys):
    run_main(["--exam", "ctfl-exam-a", "--count", "1"], exams_file, Typed(["e", "b"]))
    out = capsys.readouterr().out
    assert "Please type one letter from a, b, c, d." in out
    assert "ctfl-exam-a: 1/1 right" in out


def test_score_line_says_fail_below_65_percent(exams_file, capsys):
    run_main(["--exam", "ctfl-exam-a"], exams_file, Typed(["a", "a,b", "a"]))
    assert "ctfl-exam-a: 0/3 right, 0.0% FAIL" in capsys.readouterr().out


def test_pass_rule_is_the_same_as_exam_check(tmp_path, capsys):
    """Thirteen right out of twenty is exactly 65%, which passes."""
    rows = [row("ctfl-exam-a", n, 1, ["a"], f"Question {n}?") for n in range(1, 21)]
    path = tmp_path / "exams.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    answers = ["a"] * 13 + ["b"] * 7
    run_main(["--exam", "ctfl-exam-a"], path, Typed(answers))
    assert "ctfl-exam-a: 13/20 right, 65.0% PASS" in capsys.readouterr().out


def test_count_limits_the_quiz_to_the_first_questions_in_exam_order(exams_file, capsys):
    run_main(["--exam", "ctfl-exam-a", "--count", "2"], exams_file, Typed(["b", "ac"]))
    out = capsys.readouterr().out
    assert "Question 2 of 2" in out
    assert "Third question?" not in out


def test_without_count_the_whole_exam_is_served_even_past_the_default_of_five(tmp_path, capsys):
    rows = [row("ctfl-exam-a", n, 1, ["a"], f"Question {n} text?") for n in range(1, 8)]
    path = tmp_path / "exams.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    run_main(["--exam", "ctfl-exam-a"], path, Typed(["a"] * 7))
    out = capsys.readouterr().out
    assert "Question 7 of 7" in out
    assert "ctfl-exam-a: 7/7 right, 100.0% PASS" in out


def test_count_above_the_exam_size_serves_all_and_says_so(exams_file, capsys):
    run_main(["--exam", "ctfl-exam-a", "--count", "10"], exams_file, Typed(["b", "ac", "d"]))
    out = capsys.readouterr().out
    assert "This exam has 3 questions, so the quiz has all 3." in out
    assert "Question 3 of 3" in out


def test_shuffle_serves_every_question_once(exams_file, capsys):
    # The order is random, so the answers alternate: a one-letter answer, then a two-letter one.
    # Each question takes the first answer of the right shape, so all three get answered.
    run_main(["--exam", "ctfl-exam-a", "--shuffle"], exams_file, Typed(["a", "ac"] * 5), random.Random(4))
    out = capsys.readouterr().out
    for text in ("One answer, number one?", "Pick two, number two?", "Third question?"):
        assert out.count(text) == 1
    assert "stopped early" not in out
    assert "ctfl-exam-a: " in out


def test_unknown_exam_is_an_error_that_lists_the_valid_ids(exams_file, capsys):
    code = run_main(["--exam", "ctfl-exam-z"], exams_file)
    err = capsys.readouterr().err
    assert code == 1
    assert "unknown exam 'ctfl-exam-z'" in err
    assert "ctfl-exam-a, ctfl-exam-b" in err


def test_missing_exams_file_is_an_error(tmp_path, capsys):
    code = run_main(["--exam", "ctfl-exam-a"], tmp_path / "exams.jsonl")
    assert code == 1
    assert "exams.jsonl not found" in capsys.readouterr().err


def test_exam_and_cert_together_is_an_error(exams_file, capsys):
    code = run_main(["--exam", "ctfl-exam-a", "--cert", "CTFL"], exams_file)
    assert code == 1
    assert "not both" in capsys.readouterr().err


def test_neither_exam_nor_cert_is_an_error(exams_file, capsys):
    assert run_main([], exams_file) == 1
    assert "--exam ID or --cert NAME" in capsys.readouterr().err


@pytest.mark.parametrize("stop", [EOFError(), KeyboardInterrupt()])
def test_stopping_early_prints_the_score_so_far(exams_file, capsys, stop):
    typed = Typed(["b", stop])  # the first answer is right, the second question is cut off
    code = run_main(["--exam", "ctfl-exam-a"], exams_file, typed)
    out = capsys.readouterr().out
    assert code == 1
    assert "quiz stopped early" in out
    assert "Score so far: 1/1 right" in out
    assert "cost: $0.0000" in out


def test_run_exam_quiz_does_not_count_a_question_cut_off_part_way():
    outcomes, finished = run_exam_quiz([ONE, TWO], Typed(["b"]))
    assert outcomes == [True] and finished is False


def test_chapter_with_exam_is_an_error(exams_file, capsys):
    assert run_main(["--exam", "ctfl-exam-a", "--chapter", "4"], exams_file) == 1
    assert "--chapter only works with --cert" in capsys.readouterr().err


def test_shuffle_with_cert_is_an_error(tmp_path, capsys):
    code = main(["--cert", "CTFL", "--shuffle"], client=None, input_fn=Typed([]), exams_path=tmp_path / "x.jsonl")
    assert code == 1
    assert "--shuffle only works with --exam" in capsys.readouterr().err
