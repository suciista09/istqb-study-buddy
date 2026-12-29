Issue #10 (quiz generator), round 1. Added app/quiz.py: Haiku writes one question per random section via a record_question tool, then code checks format, evidence quote (5-40 words, in section, case/space-insensitive), and a self-check by exam_check's chooser; grading is by code.
Criteria 1-10 met: CLI args and count x 2 attempts (criterion 6, stops at count); rejects counted by format/evidence/self-check/API error; bad cert and empty chapter exit 1; cost from exam_check prices; unit tests use fake client and input; one @paid test with 2 real CTFL questions.
Unsure: attempts use distinct random sections, so a chapter with fewer sections than count x 2 gives fewer questions (shown in the reject line); a self-check API error counts as self-check reject.
Unsure: the citation is "CTFL 4.0.1, 1.4.3, page 22" (no title), reusing answer.format_citation.
Tests: uv run pytest -m "not paid" -> 204 passed, 5 skipped, 5 deselected (paid test not run).
