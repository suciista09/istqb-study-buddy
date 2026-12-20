import json

from app.ingest import ingest

FAKE_PAGES = ["1.1 Testing Basics\nTesting finds defects.", "1.2 Next\nMore text."]


def fake_reader(path):
    return FAKE_PAGES


def syllabus_entry(id_: str) -> dict:
    return {"id": id_, "cert": "CTFL", "kind": "syllabus", "version": "4.0.1", "url": "x"}


def test_writes_one_json_line_per_chunk_with_required_fields(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "ctfl-syllabus.pdf").write_bytes(b"%PDF")
    out = tmp_path / "processed" / "chunks.jsonl"

    code = ingest([syllabus_entry("ctfl-syllabus")], raw, out, fake_reader)

    assert code == 0
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [r["section"] for r in rows] == ["1.1", "1.2"]
    assert set(rows[0]) == {"cert", "syllabus_version", "section", "title", "page", "text"}
    assert rows[0]["syllabus_version"] == "4.0.1"


def test_non_syllabus_entries_are_ignored(tmp_path):
    exam = {"id": "ctfl-exam-a-questions", "cert": "CTFL", "kind": "exam-questions", "version": "A 1.7", "url": "x"}
    out = tmp_path / "chunks.jsonl"

    code = ingest([exam], tmp_path, out, fake_reader)

    assert code == 0
    assert out.read_text(encoding="utf-8") == ""


def test_missing_pdf_fails_and_writes_nothing(tmp_path, capsys):
    out = tmp_path / "chunks.jsonl"

    code = ingest([syllabus_entry("ctfl-syllabus")], tmp_path, out, fake_reader)

    assert code == 1
    assert not out.exists()
    assert "ctfl-syllabus: missing" in capsys.readouterr().out
