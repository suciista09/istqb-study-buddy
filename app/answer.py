"""Answer a question from the top syllabus sections, with citations.

The top sections come from app/search.py. Only those sections are sent to
Claude, which must cite them by number. Citations the model invents are dropped.

Run with: uv run python -m app.answer "what is a test oracle" [--cert CTFL]
Needs ANTHROPIC_API_KEY and the chunks (see app/search.py).
"""

import argparse
import os
import sys
from pathlib import Path

import anthropic

from app.search import CHUNKS_PATH, SearchError, search

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 1024
TOOL_NAME = "record_answer"
NOT_COVERED = "The ISTQB syllabi do not cover this question, so I cannot answer it from them."
CREDIT = "Source: ISTQB syllabi, © International Software Testing Qualifications Board (istqb.org)"
INSTRUCTIONS = """You answer questions about the ISTQB syllabi.
Use only the numbered sections the user gives you. Never use general knowledge.
Set covered to true if the sections contain information that answers the question, fully or in part.
A missing formal definition is not a reason to set covered to false.
Set covered to false only when the sections say nothing relevant to the question.
When covered is true, cite every section you used by its number in cited_sections.
Keep the answer short: a few sentences."""
TOOL = {
    "name": TOOL_NAME,
    "description": "Record the answer, the section numbers it uses, and whether the sections cover the question.",
    "input_schema": {
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
            "cited_sections": {"type": "array", "items": {"type": "integer"}},
            "covered": {"type": "boolean"},
        },
        "required": ["answer", "cited_sections", "covered"],
    },
}


class AnswerError(Exception):
    """An answer the tool cannot give. The message tells the user what went wrong."""


def make_client() -> anthropic.Anthropic:
    """Return an Anthropic client. Raise AnswerError if ANTHROPIC_API_KEY is not set."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise AnswerError("ANTHROPIC_API_KEY is not set. Export your Anthropic API key and try again.")
    return anthropic.Anthropic()


def format_sections(sections: list[dict]) -> str:
    """Return the sections as numbered blocks, numbered from 1 in the order given."""
    blocks = [
        f"[{number}] {row['cert']} {row['syllabus_version']}, {row['section']} "
        f"{row['title']} (page {row['page']})\n{row['text']}"
        for number, row in enumerate(sections, start=1)
    ]
    return "\n\n".join(blocks)


def build_request(question: str, sections: list[dict]) -> dict:
    """Return the Messages API arguments. The cacheable instructions come first."""
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": INSTRUCTIONS, "cache_control": {"type": "ephemeral"}}],
        "tools": [TOOL],
        "tool_choice": {"type": "tool", "name": TOOL_NAME},
        "messages": [{
            "role": "user",
            "content": f"Sections:\n\n{format_sections(sections)}\n\nQuestion: {question}",
        }],
    }


def read_tool_input(response) -> dict:
    """Return the structured input the model recorded. Raise AnswerError if there is none."""
    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == TOOL_NAME:
            return dict(block.input)
    reason = getattr(response, "stop_reason", None) or "unknown"
    raise AnswerError(f"Claude did not return an answer in the expected form (stop reason: {reason}). Try again.")


def call_model(client, question: str, sections: list[dict]) -> dict:
    """Send the sections and question to Claude. Raise AnswerError if the API call fails."""
    try:
        response = client.messages.create(**build_request(question, sections))
    except anthropic.APIError as error:
        raise AnswerError(f"the Claude API call failed: {error}") from error
    return read_tool_input(response)


def valid_citations(cited, sections: list[dict]) -> list[dict]:
    """Return a citation for each valid section number, in order, dropping invented ones.

    A number is valid if it is an integer that points at a section that was sent.
    Repeats are dropped.
    """
    citations, seen = [], set()
    for number in cited if isinstance(cited, list) else []:
        if isinstance(number, bool) or not isinstance(number, int):
            continue
        if not 1 <= number <= len(sections) or number in seen:
            continue
        seen.add(number)
        row = sections[number - 1]
        citations.append({
            "cert": row["cert"],
            "syllabus_version": row["syllabus_version"],
            "section": row["section"],
            "title": row["title"],
            "page": row["page"],
        })
    return citations


def not_covered() -> dict:
    """Return the result for a question the syllabi do not cover."""
    return {"answer": NOT_COVERED, "citations": [], "covered": False}


def answer(question: str, cert: str | None = None, client=None, k: int = 5,
           path: Path = CHUNKS_PATH) -> dict:
    """Return {answer, citations, covered} for the question, using the top k sections.

    Pass cert to use one syllabus only. Pass a client to replace the real Anthropic
    client (tests do). Raise SearchError for a bad question, cert or missing chunks,
    and AnswerError when the API key is missing or the API call fails.
    """
    sections = search(question, cert, k=k, path=path)
    if not sections:
        return not_covered()
    if client is None:
        client = make_client()
    reply = call_model(client, question, sections)
    citations = valid_citations(reply.get("cited_sections"), sections)
    text = str(reply.get("answer", "")).strip()
    if reply.get("covered") is not True or not citations or not text:
        return not_covered()
    return {"answer": text, "citations": citations, "covered": True}


def format_citation(citation: dict) -> str:
    """Return a citation as it is printed, e.g. 'CTFL 4.0.1, 1.4.3, page 22'."""
    return f"{citation['cert']} {citation['syllabus_version']}, {citation['section']}, page {citation['page']}"


def format_answer(result: dict) -> str:
    """Return the printed answer: the text, the citations, then the credit line."""
    lines = [result["answer"], ""]
    lines += [format_citation(c) for c in result["citations"]]
    lines.append(CREDIT)
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser for the answer tool."""
    parser = argparse.ArgumentParser(description="Answer a question from the ISTQB syllabi.")
    parser.add_argument("question", help="the question, in your own words")
    parser.add_argument("--cert", help="use one syllabus only: CTFL, CT-AI, CT-GenAI")
    return parser


def main(argv: list[str] | None = None, client=None, path: Path = CHUNKS_PATH) -> int:
    """Print the answer to the command line question. Return an exit code."""
    args = build_parser().parse_args(argv)
    try:
        result = answer(args.question, args.cert, client=client, path=path)
    except (SearchError, AnswerError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(format_answer(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
