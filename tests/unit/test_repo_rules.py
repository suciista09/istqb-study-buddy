from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_istqb_pdfs_are_never_committed():
    """data/raw/ holds the copyrighted ISTQB PDFs, so git must ignore it."""
    assert "data/raw/" in (ROOT / ".gitignore").read_text().splitlines()


def test_sources_are_official_istqb_links():
    import json
    sources = json.loads((ROOT / "data" / "sources.json").read_text())
    assert sources, "no sources listed"
    for s in sources:
        assert s["url"].startswith("https://istqb.org/"), s
