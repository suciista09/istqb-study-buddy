# Dev notes, issue #8 (round 2)

- QA finding 8 (dollar cost) NOT fixed: `PRICE_PER_MTOK` in `app/exam_check.py` is still `None`. I could not confirm claude-haiku-5-5 pricing (web tools were not permitted in this run), and I won't guess prices. To close it: set `PRICE_PER_MTOK` from the pricing page (input, output, cache_write, cache_read per million tokens); the run then prints `cost: $...`.
- Once prices are set, `tests/acceptance/test_issue_8.py::test_criterion_8_prints_total_cost_in_dollars` will XPASS and fail under `strict=True`. QA must remove its xfail marker (that file is QA's, so I did not touch it).
- `uv run pytest -m "not paid"`: 167 passed, 5 skipped, 4 deselected, 1 xfailed (the criterion 8 xfail above).
