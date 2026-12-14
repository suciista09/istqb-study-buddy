# Dev notes, issue #1

- Built `app/download.py` (urllib, skips existing files, checks `%PDF`, names failed ids, exit 1), `app/chunks.py` (plain text to section chunks, no PDF code) and `app/ingest.py` (pypdf reads the 3 syllabi and writes `data/processed/chunks.jsonl`). `data/processed/` added to `.gitignore`.
- PDF library: `pypdf` (`uv add pypdf`). Pure Python, no system packages, and it reads all three syllabi.
- Criteria 1-3 are covered by `tests/unit/test_download.py`; 4-6 by `tests/unit/test_chunks.py` and `test_ingest.py`; 7 by `.gitignore`. Tests use fake fetchers and plain text, no network.
- Checked by hand on the real PDFs: all 15 files download, and ingest gives 97 CTFL, 83 CT-AI and 65 CT-GenAI chunks. TOC, revision history and references give no chunks.
- My choices (unsure): repeated headings are merged into one chunk; `page` is the PDF page where the chunk starts; chapter-level "0" chunks have empty text; a heading that wraps onto two lines keeps only its first line as title (e.g. CT-GenAI 0.5).
