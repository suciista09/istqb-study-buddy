# Dev notes, issue #4

- Added `app/search.py` (BM25 written by hand, no new dependency; `search(question, cert=None, k=5, path=...)`, CLI prints rank, cert, section, title, page, score and a 150-char snippet) and `app/eval_search.py` (recall@5 per cert and overall, lists misses).
- Criteria 1-6 are covered by `tests/unit/test_search.py`; 7 by `tests/unit/test_eval_search.py` (fake chunks, no network). Punctuation-only questions count as empty (criterion 5).
- Choices (unsure): question file fields are `question`, `cert`, `section`; eval searches all syllabi (cert=None) and groups by the expected cert; zero-score chunks are dropped; chunk titles are indexed with the text.
- Not run: real recall@5 (no `data/processed/chunks.jsonl` or `search_questions.jsonl` in this checkout) and ruff (command needed approval). `uv run pytest -m "not paid"`: 55 passed.
