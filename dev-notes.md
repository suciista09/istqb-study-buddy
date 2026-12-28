# Dev notes, issue #8 (round 1)

- Added `app/exams.py` (parses 6 exam pairs from the downloaded PDFs: 240 questions, no warnings) and `app/exam_check.py` (tool-call scoring, top 5 sections of the question's own cert, PASS at 65%, results in `results/exam_check.jsonl`).
- Layouts handled: questions use `Question #N (x Point)`, `a)` options, `Select ONE/TWO option(s)` or `answer(s)`; answer key is a two-column table, read per entry. Table-of-contents lines and `A`-series additional questions are ignored; duplicate numbers and key conflicts are skipped with a warning.
- Not done: prices in `PRICE_PER_MTOK` are unset (could not confirm Haiku 5.5 pricing), so the run prints token totals and "cost not computed". Paid test and a live CLI run were not executed (no API calls made).
- `uv run pytest -m "not paid"`: 150 passed, 5 skipped, 3 deselected.
