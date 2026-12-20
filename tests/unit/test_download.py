from app.download import download_all, download_one, is_pdf

PDF_BYTES = b"%PDF-1.4 fake"


def entry(id_: str) -> dict:
    return {"id": id_, "url": f"https://istqb.org/{id_}"}


def test_is_pdf_checks_the_signature():
    assert is_pdf(PDF_BYTES)
    assert not is_pdf(b"<html>error</html>")


def test_download_saves_pdf_as_id_named_file(tmp_path):
    status = download_one(entry("ctfl-syllabus"), tmp_path, lambda url: PDF_BYTES)
    assert status == "downloaded"
    assert (tmp_path / "ctfl-syllabus.pdf").read_bytes() == PDF_BYTES


def test_existing_file_is_skipped_without_fetching(tmp_path):
    (tmp_path / "ctfl-syllabus.pdf").write_bytes(PDF_BYTES)

    def fail_if_called(url):
        raise AssertionError("should not fetch an existing file")

    assert download_one(entry("ctfl-syllabus"), tmp_path, fail_if_called) == "skipped"


def test_non_pdf_response_is_a_failure_and_nothing_is_written(tmp_path):
    try:
        download_one(entry("bad"), tmp_path, lambda url: b"<html>")
    except ValueError as error:
        assert "not a PDF" in str(error)
    else:
        raise AssertionError("expected a ValueError")
    assert not (tmp_path / "bad.pdf").exists()


def test_one_failure_does_not_stop_the_others(tmp_path, capsys):
    def fetcher(url):
        if "broken" in url:
            raise OSError("network down")
        return PDF_BYTES

    failed = download_all([entry("ok-1"), entry("broken"), entry("ok-2")], tmp_path, fetcher)

    assert failed == ["broken"]
    assert (tmp_path / "ok-1.pdf").exists()
    assert (tmp_path / "ok-2.pdf").exists()
    out = capsys.readouterr().out
    assert "ok-1: downloaded" in out
    assert "broken: failed" in out
