# ISTQB study buddy

Ask questions about the ISTQB syllabi and get answers that cite the section they come from, practise with quiz questions, and see which certificate fits you.

v1 covers three syllabi: **CTFL** (Foundation Level), **CT-AI** (AI Testing) and **CT-GenAI** (Testing with Generative AI).

This is also an experiment in **building software with an AI agent team**: a Developer agent and a QA agent work from GitHub issues, and people own the product decisions. See [docs/TEAM.md](docs/TEAM.md).

## Source material and credit

All syllabus and sample-exam content is © International Software Testing Qualifications Board (ISTQB®), https://istqb.org. This is a personal, non-commercial study project, not affiliated with or endorsed by ISTQB. The PDFs are **not** stored in this repo: `download.py` fetches them from istqb.org into `data/raw/` (git-ignored).

## Run it

```
uv sync
uv run pytest -m "not paid"     # free tests
```
