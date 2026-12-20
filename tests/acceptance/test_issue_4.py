"""Acceptance tests for issue #4: keyword search over the syllabus chunks.

One test per acceptance criterion. Criteria 1-6 use small fake chunks written
to a temporary folder, so they need no network and no real PDFs. Tests that
need the real chunks (data/processed/chunks.jsonl, made by app.download and
app.ingest) are skipped when that file is missing, as in CI.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.eval_search import evaluate, format_report
from app.search import CERTS, CHUNKS_PATH, SearchError, main, search

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS_PATH = ROOT / "tests" / "acceptance" / "search_questions.jsonl"
requires_real_chunks = pytest.mark.skipif(
    not CHUNKS_PATH.exists(), reason="needs data/processed/chunks.jsonl (app.download, app.ingest)"
)

FAKE_CHUNKS = [
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.2", "title": "Black-box test techniques",
     "page": 40, "text": "Black-box techniques derive tests from the specification, not the code."},
    {"cert": "CTFL", "syllabus_version": "4.0.1", "section": "4.3", "title": "White-box test techniques",
     "page": 42, "text": "White-box techniques use the structure of the code."},
    {"cert": "CT-AI", "syllabus_version": "2.0", "section": "2.1", "title": "Test oracles",
     "page": 10, "text": "A test oracle is a source of information for determining the expected result."},
    {"cert": "CT-GenAI", "syllabus_version": "1.1", "section": "3.1", "title": "Hallucinations",
     "page": 20, "text": "Hallucinations are plausible but wrong answers from a language model."},
]


@pytest.fixture
def chunks_file(tmp_path):
    """Write the fake chunks to a JSON lines file and return its path."""
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in FAKE_CHUNKS) + "\n", encoding="utf-8")
    return path


def load_real_questions() -> list[dict]:
    """Return the question set QA wrote for this story."""
    return [json.loads(line) for line in QUESTIONS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]


# --- Criterion 1: search returns up to k chunks, best first, each with a score

def test_criterion_1_returns_up_to_k_chunks_best_first_with_scores(chunks_file):
    results = search("test oracle expected result", cert=None, k=5, path=chunks_file)

    assert 0 < len(results) <= 5
    assert results[0]["section"] == "2.1"
    scores = [row["score"] for row in results]
    assert scores == sorted(scores, reverse=True)
    assert all(isinstance(score, float) and score > 0 for score in scores)


@requires_real_chunks
def test_criterion_1_real_chunks_default_call_gives_five_scored_results():
    results = search("what is a test oracle", cert=None, k=5)

    assert len(results) == 5
    scores = [row["score"] for row in results]
    assert scores == sorted(scores, reverse=True)


# --- Criterion 2: --cert restricts results; unknown cert lists the valid ones

@pytest.mark.parametrize("cert", CERTS)
def test_criterion_2_cert_filter_returns_only_that_syllabus(chunks_file, cert):
    results = search("test techniques expected result answers", cert=cert, path=chunks_file)

    assert results, "expected at least one match for the filtered syllabus"
    assert {row["cert"] for row in results} == {cert}


def test_criterion_2_unknown_cert_is_an_error_listing_valid_certs(chunks_file):
    with pytest.raises(SearchError) as error:
        search("test oracle", cert="ISTQB-ADVANCED", path=chunks_file)

    for valid in CERTS:
        assert valid in str(error.value)


def test_criterion_2_cli_unknown_cert_prints_error_and_returns_1(chunks_file, capsys):
    assert main(["test oracle", "--cert", "NOPE"], path=chunks_file) == 1
    err = capsys.readouterr().err
    assert "CTFL, CT-AI, CT-GenAI" in err


# --- Criterion 3: the CLI prints rank, cert, section, title, page and a 150-char snippet

def test_criterion_3_cli_prints_rank_cert_section_title_page_and_snippet(chunks_file, capsys):
    assert main(["what is a test oracle"], path=chunks_file) == 0

    first = capsys.readouterr().out.splitlines()[0]
    assert first.startswith("1. [CT-AI] 2.1 Test oracles (page 10, score ")


@requires_real_chunks
def test_criterion_3_module_command_prints_results_with_snippets():
    completed = subprocess.run(
        [sys.executable, "-m", "app.search", "what is a test oracle"],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )

    assert completed.returncode == 0, completed.stderr
    lines = completed.stdout.splitlines()
    assert lines[0].startswith("1. [")
    assert lines[1].startswith("   ")
    assert len(lines[1].strip()) <= 150 + len("...")


# --- Criterion 4: case and punctuation ignored; hyphen matches spaced form

def test_criterion_4_case_and_punctuation_are_ignored(chunks_file):
    upper = search("TEST ORACLE!!!", path=chunks_file)
    plain = search("test oracle", path=chunks_file)

    assert upper[0]["section"] == "2.1"
    assert [row["section"] for row in upper] == [row["section"] for row in plain]


def test_criterion_4_hyphenated_term_matches_spaced_form(chunks_file):
    results = search("black box", path=chunks_file)

    assert results[0]["section"] == "4.2"


def test_criterion_4_hyphenated_question_matches_spaced_text(chunks_file):
    results = search("black-box", path=chunks_file)

    assert results[0]["section"] == "4.2"


# --- Criterion 5: an empty question is an error and gives no results

@pytest.mark.parametrize("question", ["", "   ", "?!"])
def test_criterion_5_empty_question_is_an_error_with_no_results(chunks_file, question):
    with pytest.raises(SearchError, match="empty"):
        search(question, path=chunks_file)


def test_criterion_5_cli_empty_question_prints_error_and_no_results(chunks_file, capsys):
    assert main([""], path=chunks_file) == 1

    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert captured.out == ""


# --- Criterion 6: missing chunks file says to run app.download, then app.ingest

def test_criterion_6_missing_chunks_message_names_download_and_ingest(tmp_path):
    with pytest.raises(SearchError) as error:
        search("test oracle", path=tmp_path / "chunks.jsonl")

    message = str(error.value)
    assert "app.download" in message
    assert "app.ingest" in message


def test_criterion_6_cli_missing_chunks_returns_1_with_the_same_hint(tmp_path, capsys):
    assert main(["test oracle"], path=tmp_path / "chunks.jsonl") == 1

    err = capsys.readouterr().err
    assert "app.download" in err and "app.ingest" in err


# --- Criterion 7: the question set and the recall report

def test_criterion_7_question_set_has_at_least_20_well_formed_questions():
    questions = load_real_questions()

    assert len(questions) >= 20
    for item in questions:
        assert item["question"].strip(), item
        assert item["cert"] in CERTS, item
        assert item["section"], item


def test_criterion_7_question_set_covers_every_syllabus():
    certs = {item["cert"] for item in load_real_questions()}

    assert certs == set(CERTS)


def test_criterion_7_questions_are_not_copied_headings():
    if not CHUNKS_PATH.exists():
        pytest.skip("needs data/processed/chunks.jsonl to compare against headings")
    titles = {
        json.loads(line)["title"].casefold()
        for line in CHUNKS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()
    }

    copied = [item["question"] for item in load_real_questions() if item["question"].casefold() in titles]

    assert copied == []


@requires_real_chunks
def test_criterion_7_every_expected_section_exists_in_the_real_chunks():
    real = {
        (json.loads(line)["cert"], json.loads(line)["section"])
        for line in CHUNKS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()
    }

    missing = [item for item in load_real_questions() if (item["cert"], item["section"]) not in real]

    assert missing == []


def test_criterion_7_report_gives_recall_per_syllabus_and_overall_and_lists_misses(chunks_file):
    questions = [
        {"question": "test oracle expected result", "cert": "CT-AI", "section": "2.1"},
        {"question": "hallucinations in a language model", "cert": "CT-GenAI", "section": "9.9"},
    ]
    totals, missed = evaluate(questions, path=chunks_file)
    report = format_report(totals, missed)

    assert "recall@5 CT-AI: 1/1 = 100%" in report
    assert "recall@5 CT-GenAI: 0/1 = 0%" in report
    assert "recall@5 overall: 1/2 = 50%" in report
    assert "hallucinations in a language model" in report


@requires_real_chunks
def test_criterion_7_real_recall_report_prints_per_syllabus_and_overall():
    totals, missed = evaluate(load_real_questions())
    report = format_report(totals, missed)

    for cert in CERTS:
        assert f"recall@5 {cert}:" in report
    assert "recall@5 overall:" in report
