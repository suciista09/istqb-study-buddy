# Dev notes, issue #6 (round 2)

- Finding 1 fixed: INSTRUCTIONS now say covered is true when the sections answer the question fully or in part; a missing formal definition is not a reason for false. Covered by `test_partial_answer_is_covered_and_instructions_say_so`.
- Finding 2 fixed: `read_tool_input` raises AnswerError with the stop_reason when Claude returns no `record_answer` call (it no longer returns `{}`, which showed as not covered). Covered by `test_reply_without_tool_call_raises_answer_error_with_stop_reason` and two `read_tool_input` tests.
- Paid tests not run in this round (no API calls made); the CEO runs them locally. Real cost of one answer is still not measured.
- `uv run pytest -m "not paid"`: 110 passed, 5 skipped, 2 deselected.
