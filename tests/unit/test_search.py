import json

import pytest

from app.search import SearchError, main, search, tokenize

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


@pytest.fixture
def chunks_file(tmp_path):
    path = tmp_path / "chunks.jsonl"
    path.write_text("\n".join(json.dumps(c) for c in FAKE_CHUNKS) + "\n", encoding="utf-8")
    return path


def test_results_are_ranked_best_first_with_scores(chunks_file):
    results = search("test oracle", path=chunks_file)
    assert results[0]["section"] == "2.1"
    assert [r["score"] for r in results] == sorted((r["score"] for r in results), reverse=True)
    assert all(r["score"] > 0 for r in results)


def test_at_most_k_results_and_no_zero_score_chunks(chunks_file):
    assert len(search("test", k=2, path=chunks_file)) == 2
    assert search("zebra", path=chunks_file) == []


def test_cert_filter_returns_only_that_syllabus(chunks_file):
    results = search("test techniques", cert="CTFL", path=chunks_file)
    assert results and {r["cert"] for r in results} == {"CTFL"}


def test_cert_name_ignores_case(chunks_file):
    assert search("oracle", cert="ct-ai", path=chunks_file)[0]["cert"] == "CT-AI"


def test_unknown_cert_lists_valid_certs(chunks_file):
    with pytest.raises(SearchError) as error:
        search("oracle", cert="ISTQB", path=chunks_file)
    assert "CTFL, CT-AI, CT-GenAI" in str(error.value)


def test_hyphenated_term_matches_spaced_form(chunks_file):
    assert search("black box", path=chunks_file)[0]["section"] == "4.2"


def test_matching_ignores_case_and_punctuation(chunks_file):
    assert search("TEST ORACLE!!!", path=chunks_file)[0]["section"] == "2.1"
    assert tokenize("Black-box, test's oracle?") == ["black", "box", "test", "s", "oracle"]


@pytest.mark.parametrize("question", ["", "   ", "???"])
def test_empty_question_is_an_error_with_no_results(chunks_file, question):
    with pytest.raises(SearchError, match="empty"):
        search(question, path=chunks_file)


def test_missing_chunks_file_says_what_to_run(tmp_path):
    with pytest.raises(SearchError) as error:
        search("oracle", path=tmp_path / "chunks.jsonl")
    message = str(error.value)
    assert "app.download" in message and "app.ingest" in message


def test_cli_prints_rank_cert_section_title_page_and_snippet(chunks_file, capsys):
    assert main(["test oracle"], path=chunks_file) == 0
    out = capsys.readouterr().out
    assert out.startswith("1. [CT-AI] 2.1 Test oracles (page 10, score ")
    assert "A test oracle is a source of information" in out


def test_cli_snippet_is_cut_at_150_characters(tmp_path, capsys):
    long_text = "oracle " * 60
    path = tmp_path / "chunks.jsonl"
    path.write_text(json.dumps({**FAKE_CHUNKS[2], "text": long_text}) + "\n", encoding="utf-8")
    main(["oracle"], path=path)
    snippet = capsys.readouterr().out.splitlines()[1].strip()
    assert snippet == long_text[:150] + "..."


def test_cli_empty_question_prints_error_and_returns_1(chunks_file, capsys):
    assert main([""], path=chunks_file) == 1
    assert "error:" in capsys.readouterr().err


def test_cli_missing_chunks_returns_1(tmp_path, capsys):
    assert main(["oracle"], path=tmp_path / "missing.jsonl") == 1
    assert "app.ingest" in capsys.readouterr().err
