# Dev notes, issue #6

- Added `app/answer.py`: `answer(question, cert=None, client=None, k=5, path=...)` searches the top 5 sections, sends them to `claude-haiku-5-5` and returns `{answer, citations, covered}`; the CLI prints the answer, `CTFL 4.0.1, 1.4.3, page 22` lines and an ISTQB credit line. Citations also carry `syllabus_version` (needed for that print format).
- Criteria 1-6 are covered by `tests/unit/test_answer.py` with a fake client (no API call); criterion 7's paid test (3 real questions) is there too, marked `paid`.
- Choices (unsure): structured output is a forced tool call (`record_answer`) with `cited_sections` as section numbers `[n]`, validated against the sections sent; a model answer with `covered` false or no valid citation returns the fixed "not covered" text; the API key is checked before the call.
- Real cost of one answer: not measured (no API key in this run, and the paid test was not run). Not run: ruff (command needed approval); `uv run pytest -m "not paid"`: 91 passed, 5 skipped, 1 deselected.
