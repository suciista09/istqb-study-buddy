# Rules for every agent working in this repo

## Product
ISTQB study buddy: answers questions about the ISTQB syllabi (CTFL, CT-AI, CT-GenAI) with citations, and generates practice quizzes.
Every answer must cite syllabus + section (e.g. "CTFL 4.0, 1.4.3"). If the syllabi don't cover a question, say so; never answer from general knowledge.

## Stack
- Python 3.13, uv, pytest. Code in `app/`, tests in `tests/`.
- Model calls: Anthropic SDK, model `claude-haiku-5-5`, unless the story says otherwise.
- Add a dependency with `uv add <pkg>` (dev-only: `uv add --dev <pkg>`). Never edit uv.lock by hand.

## Data and copyright
- ISTQB PDFs go in `data/raw/` and are NEVER committed (it is in .gitignore).
- Never paste long syllabus or sample-exam text into code, tests or docs. Short quotes in test expectations are fine.

## Tests
- `uv run pytest -m "not paid"` must pass before you finish. It must not call the Anthropic API.
- Tests that call the real API are marked `@pytest.mark.paid`.
- `tests/unit/` belongs to the Developer. `tests/acceptance/` belongs to QA.

## Style
- Small functions, plain names, a docstring on every public function.
- No new folders at the top level without a story asking for it.
