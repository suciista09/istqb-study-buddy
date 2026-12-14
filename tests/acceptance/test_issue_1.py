"""Acceptance tests for issue #1: download the ISTQB documents and split the syllabi into sections.

One test per acceptance criterion. No network and no real PDFs: the fetcher
and the PDF reader are replaced with fakes.
"""

import json
from pathlib import Path

import pytest

from app import download, ingest
from app.chunks import MAX_WORDS, chunk_syllabus

ROOT = Path(__file__).resolve().parents[2]
PDF_BYTES = b"%PDF-1.7\n% fake pdf body\n"
SYLLABUS_CERTS = {"CTFL", "CT-AI", "CT-GenAI"}


def sources() -> list[dict]:
    """Return the real entries from data/sources.json."""
    return json.loads((ROOT / "data" / "sources.json").read_text(encoding="utf-8"))


def pdf_fetcher(bad_ids: frozenset[str] = frozenset(), calls: list | None = None):
    """Return a fake fetcher that serves a PDF, except for URLs of the bad ids."""
    def fetch(url: str) -> bytes:
        if calls is not None:
            calls.append(url)
        if any(f"download_id={bad}" in url for bad in bad_ids):
            return b"<html>not a pdf</html>"
        return PDF_BYTES
    return fetch


# --- Criterion 1: every entry is saved as data/raw/<id>.pdf, one status line per file

def test_criterion_1_every_entry_is_saved_with_one_status_line(tmp_path, capsys):
    entries = sources()
    failed = download.download_all(entries, raw_dir=tmp_path, fetcher=pdf_fetcher())

    assert failed == []
    for entry in entries:
        assert (tmp_path / f"{entry['id']}.pdf").read_bytes() == PDF_BYTES
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == len(entries)
    assert all(line.endswith("downloaded") for line in lines)


# --- Criterion 2: an existing file is skipped

def test_criterion_2_existing_file_is_skipped_not_downloaded_again(tmp_path, capsys):
    existing = tmp_path / "ctfl-syllabus.pdf"
    existing.write_bytes(b"%PDF-old copy")
    calls: list[str] = []
    entry = {"id": "ctfl-syllabus", "url": "https://istqb.org/?download_id=3345"}

    status = download.download_one(entry, tmp_path, pdf_fetcher(calls=calls))

    assert status == "skipped"
    assert calls == []
    assert existing.read_bytes() == b"%PDF-old copy"
    assert download.download_all([entry], tmp_path, pdf_fetcher(calls=calls)) == []
    assert calls == []
    assert "ctfl-syllabus: skipped" in capsys.readouterr().out


# --- Criterion 3: failed or non-PDF downloads do not stop the others

def test_criterion_3_non_pdf_response_is_named_and_others_still_download(tmp_path, capsys):
    entries = sources()[:4]
    bad = entries[1]
    bad_download_id = bad["url"].split("download_id=")[1]
    failed = download.download_all(
        entries, raw_dir=tmp_path, fetcher=pdf_fetcher(frozenset({bad_download_id})),
    )

    assert failed == [bad["id"]]
    assert not (tmp_path / f"{bad['id']}.pdf").exists()
    for entry in entries:
        if entry is not bad:
            assert (tmp_path / f"{entry['id']}.pdf").exists()
    out = capsys.readouterr().out
    assert f"{bad['id']}: failed" in out


def test_criterion_3_network_error_is_named_and_others_still_download(tmp_path, capsys):
    entries = sources()[:3]

    def flaky(url: str) -> bytes:
        if "download_id=3352" in url:
            raise OSError("connection reset")
        return PDF_BYTES

    failed = download.download_all(entries, raw_dir=tmp_path, fetcher=flaky)

    assert failed == ["ctfl-exam-a-questions"]
    assert (tmp_path / "ctfl-syllabus.pdf").exists()
    assert (tmp_path / "ctfl-exam-a-answers.pdf").exists()
    assert "ctfl-exam-a-questions: failed" in capsys.readouterr().out


def test_criterion_3_command_exits_nonzero_when_a_file_fails(tmp_path, monkeypatch, capsys):
    entries = [
        {"id": "good", "url": "https://istqb.org/?download_id=1"},
        {"id": "bad", "url": "https://istqb.org/?download_id=2"},
    ]
    real_download_all = download.download_all
    monkeypatch.setattr(download, "load_sources", lambda: entries)
    monkeypatch.setattr(
        download, "download_all",
        lambda items: real_download_all(items, raw_dir=tmp_path, fetcher=pdf_fetcher(frozenset({"2"}))),
    )

    assert download.main() == 1
    assert "bad" in capsys.readouterr().err
    assert (tmp_path / "good.pdf").exists()


def test_criterion_3_command_exits_zero_when_everything_downloads(tmp_path, monkeypatch):
    entries = sources()[:2]
    real_download_all = download.download_all
    monkeypatch.setattr(download, "load_sources", lambda: entries)
    monkeypatch.setattr(
        download, "download_all",
        lambda items: real_download_all(items, raw_dir=tmp_path, fetcher=pdf_fetcher()),
    )

    assert download.main() == 0


# --- Criterion 4: ingest writes data/processed/chunks.jsonl with the required fields

def fake_syllabus_pages(path: Path) -> list[str]:
    """Return a small fake syllabus body for any syllabus PDF path."""
    return [
        "Table of Contents\n1. Fundamentals ........ 3\n1.1 What is Testing? ..... 3",
        "1 Fundamentals\n1.1 What is Testing?\nTesting finds defects.\n1.2 Why Testing?\nIt reduces risk.",
    ]


def test_criterion_4_ingest_writes_one_line_per_chunk_with_required_fields(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    for entry in sources():
        if entry["kind"] == "syllabus":
            (raw / f"{entry['id']}.pdf").write_bytes(PDF_BYTES)
    out = tmp_path / "data" / "processed" / "chunks.jsonl"

    code = ingest.ingest(sources(), raw, out, reader=fake_syllabus_pages)

    assert code == 0
    lines = out.read_text(encoding="utf-8").splitlines()
    chunks = [json.loads(line) for line in lines]
    assert len(chunks) == 3 * 3  # three syllabi, three chunks each in the fake text
    for chunk in chunks:
        assert set(chunk) == {"cert", "syllabus_version", "section", "title", "page", "text"}
    assert {c["cert"] for c in chunks} == SYLLABUS_CERTS
    assert {c["section"] for c in chunks} == {"1", "1.1", "1.2"}


def test_criterion_4_ingest_ignores_exam_files_and_needs_only_syllabi(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    for entry in sources():
        if entry["kind"] == "syllabus":
            (raw / f"{entry['id']}.pdf").write_bytes(PDF_BYTES)
    out = tmp_path / "chunks.jsonl"

    assert ingest.ingest(sources(), raw, out, reader=fake_syllabus_pages) == 0


def test_criterion_4_missing_syllabus_pdf_is_named_and_exit_is_nonzero(tmp_path, capsys):
    raw = tmp_path / "raw"
    raw.mkdir()
    out = tmp_path / "chunks.jsonl"

    code = ingest.ingest(sources(), raw, out, reader=fake_syllabus_pages)

    assert code == 1
    assert "ctfl-syllabus: missing" in capsys.readouterr().out
    assert not out.exists()


# --- Criterion 5: one chunk per numbered heading; long sections are split, same section

def test_criterion_5_each_numbered_heading_gets_one_chunk():
    pages = ["1 Chapter\n1.1 First Section\nAlpha.\n1.2 Second Section\nBeta.\n2 Next\n2.1 Third\nGamma."]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    assert [c["section"] for c in chunks] == ["1", "1.1", "1.2", "2", "2.1"]
    assert len({c["section"] for c in chunks}) == len(chunks)


def test_criterion_5_section_over_800_words_is_split_and_keeps_its_section():
    words = " ".join(f"w{i}" for i in range(MAX_WORDS + 1))
    chunks = chunk_syllabus([f"1.1 Long Section\n{words}"], "CT-AI", "2.0")
    assert len(chunks) == 2
    assert {c["section"] for c in chunks} == {"1.1"}
    assert {c["title"] for c in chunks} == {"Long Section"}
    assert all(len(c["text"].split()) <= MAX_WORDS for c in chunks)
    assert " ".join(c["text"] for c in chunks) == words


def test_criterion_5_section_of_exactly_800_words_is_one_chunk():
    words = " ".join(f"w{i}" for i in range(MAX_WORDS))
    chunks = chunk_syllabus([f"1.1 Exact\n{words}"], "CTFL", "4.0.1")
    assert len(chunks) == 1


def test_criterion_5_chunk_page_is_the_page_where_the_section_starts():
    chunks = chunk_syllabus(
        ["1 Chapter\nIntro text.", "1.1 Later Section\nBody on page two."],
        "CTFL", "4.0.1",
    )
    by_section = {c["section"]: c for c in chunks}
    assert by_section["1.1"]["page"] == 2


# --- Criterion 6: TOC, revision history, copyright and references make no section chunks

def test_criterion_6_front_and_back_matter_make_no_section_chunks():
    pages = [
        "Certified Tester\nFoundation Level Syllabus\nVersion 4.0.1",
        "Copyright notice\n© International Software Testing Qualifications Board\n"
        "1.0 Initial release\nRevision history 2019 Initial version",
        "Table of Contents\n"
        "1. Fundamentals of Testing ........ 3\n"
        "1.1 What is Testing? ............. 3\n"
        "2. Testing Throughout the Lifecycle ........ 8",
        "1 Fundamentals of Testing\n1.1 What is Testing?\nTesting finds defects.\n"
        "2 Testing Throughout the Lifecycle\nLifecycles matter.",
        "3 References\nISTQB Glossary\n"
        "4 Appendix A Learning Objectives\nK1 Remember the terms.",
    ]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    assert [c["section"] for c in chunks] == ["1", "1.1", "2"]
    assert "ISTQB Glossary" not in " ".join(c["text"] for c in chunks)
    assert "Learning Objectives" not in " ".join(c["text"] for c in chunks)


def test_criterion_6_heading_in_toc_does_not_create_a_duplicate_chunk():
    pages = [
        "Table of Contents\n1.1 What is Testing? ............. 3",
        "1.1 What is Testing?\nTesting finds defects.",
    ]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    matching = [c for c in chunks if c["section"] == "1.1"]
    assert len(matching) == 1
    assert matching[0]["text"] == "Testing finds defects."
    assert "Table of Contents" not in matching[0]["text"]
    assert "............." not in matching[0]["text"]


# --- Criterion 7: data/processed/ is git-ignored

def test_criterion_7_processed_chunks_directory_is_git_ignored():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "data/processed/" in lines
