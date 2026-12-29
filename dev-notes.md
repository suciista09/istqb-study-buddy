# Dev notes, issue #8 (round 3)

- QA round 2 fixes: prices set from the CEO decision (Haiku 5.5: input 0.10, output 0.50, cache write 0.125, cache read 0.01 USD per MTok; the comment says "checked 28 Dec 2026", which I did not verify). MAX_TOKENS 128 -> 1024. The PASS check uses the exact score (integer maths). The printed percent is cut to one decimal, so 1299/2000 prints 64.9%, never 65.0%.
- Unit tests in tests/unit/test_exam_check.py updated (max_tokens, cost line, exact PASS check, cut percent). `uv run pytest -m "not paid"`: 170 passed, 5 skipped, 4 deselected, 2 failed.
- The 2 failures are QA's strict xfail markers in tests/acceptance/test_issue_8.py (criterion 6 just-under-65 and criterion 8 dollar cost). Both now pass. QA must remove those two markers; I did not touch tests/acceptance/.
