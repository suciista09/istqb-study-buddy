"""A small local web API for the study buddy, on http://127.0.0.1:8000 only.

Routes:
  GET  /                              the study page (app/web/index.html): Ask, Practice quiz, Exam check
  GET  /health
  POST /api/ask                       answer a question (app/answer.py), with cost_usd
  POST /api/quiz/start                make a cert quiz (Claude) or serve an exam (no Claude)
  POST /api/quiz/{quiz_id}/answer     grade one question (the server grades)
  GET  /api/quiz/{quiz_id}            score so far, and PASS or FAIL once an exam is done
  GET  /api/exams                     exam ids from data/processed/exams.jsonl
  GET  /api/exam-check                per-exam summary from results/exam_check.jsonl (no new run)

Quizzes are kept in server memory only. Answers and explanations are never sent
before the student answers.

Run with: uv run python -m app.web
Needs ANTHROPIC_API_KEY for /api/ask and cert quizzes. Exams and /api/exam-check need no key.
"""

import json
import random
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from app.answer import AnswerError, answer, make_client
from app.exam_check import EXAMS_PATH, RESULTS_PATH, add_usage, cost_usd, new_usage, score, summarize
from app.exam_quiz import ExamQuizError, choose_questions, exam_rows, load_exam_rows
from app.quiz import LETTERS, DEFAULT_COUNT, generate_questions, select_sections, style_pool
from app.search import CHUNKS_PATH, SearchError, load_chunks, resolve_cert, tokenize

HOST = "127.0.0.1"
PORT = 8000
CHUNKS_HELP = "uv run python -m app.download, then uv run python -m app.ingest"
EXAMS_HELP = "uv run python -m app.exams"
RESULTS_HELP = "uv run python -m app.exam_check"
PASS_WORD = "PASS"
FAIL_WORD = "FAIL"
PAGE_PATH = Path(__file__).resolve().parent / "web" / "index.html"


class WebError(Exception):
    """An error the API returns as JSON {error}, with its HTTP status."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Paths:
    """Where the data files are. Tests point these at small made-up files."""

    chunks: Path = CHUNKS_PATH
    exams: Path = EXAMS_PATH
    results: Path = RESULTS_PATH


@dataclass
class Quiz:
    """One quiz kept in memory. questions hold the answers; only public fields go to the browser."""

    mode: str
    questions: list[dict]
    results: dict[int, dict] = field(default_factory=dict)


class AskBody(BaseModel):
    """The body of POST /api/ask."""

    question: str
    cert: str | None = None


class QuizStartBody(BaseModel):
    """The body of POST /api/quiz/start."""

    mode: Literal["cert", "exam"]
    cert: str | None = None
    exam: str | None = None
    chapter: int | None = None
    count: int | None = None
    shuffle: bool = False


class AnswerBody(BaseModel):
    """The body of POST /api/quiz/{quiz_id}/answer."""

    number: int
    letters: list[str]


class RecordingClient:
    """Wraps an Anthropic client and adds up the token usage of every call it makes."""

    def __init__(self, client):
        self.client = client
        self.usage = new_usage()

    @property
    def messages(self):
        """Return this object, so client.messages.create records usage."""
        return self

    def create(self, **kwargs):
        """Call the real API and add the response's token counts to the totals."""
        response = self.client.messages.create(**kwargs)
        add_usage(self.usage, getattr(response, "usage", None))
        return response


def require_file(path: Path, help_command: str) -> None:
    """Raise a 409 error naming the command that creates the file, if the file is missing."""
    if not path.exists():
        raise WebError(409, f"{path.name} not found. Run: {help_command}")


def get_client(client):
    """Return the given client, or a real one. Raise a 503 error if ANTHROPIC_API_KEY is not set."""
    if client is not None:
        return client
    try:
        return make_client()
    except AnswerError as error:
        raise WebError(503, str(error)) from error


def read_rows(path: Path) -> list[dict]:
    """Return every row of a JSON lines file."""
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def public_question(question: dict) -> dict:
    """Return what the browser may see of a question: number, text, options and pick."""
    return {key: question[key] for key in ("number", "text", "options", "pick")}


def check_start(body: QuizStartBody) -> None:
    """Raise a 400 error if the quiz options cannot be used together."""
    if body.count is not None and body.count < 1:
        raise WebError(400, "count must be 1 or more")
    if body.mode == "cert":
        if not body.cert:
            raise WebError(400, "cert mode needs cert: CTFL, CT-AI or CT-GenAI")
        if body.exam:
            raise WebError(400, "cert mode does not take an exam id")
        if body.shuffle:
            raise WebError(400, "shuffle only works in exam mode")
    else:
        if not body.exam:
            raise WebError(400, "exam mode needs an exam id, e.g. ctfl-exam-a")
        if body.cert:
            raise WebError(400, "exam mode does not take cert")
        if body.chapter is not None:
            raise WebError(400, "chapter only works in cert mode")


def cert_questions(body: QuizStartBody, client, paths: Paths, rng) -> tuple[list[dict], int, float]:
    """Return (questions, rejected count, cost) for a generated cert quiz. Raise WebError on failure."""
    cert = resolve_cert(body.cert)
    require_file(paths.chunks, CHUNKS_HELP)
    pool = select_sections(load_chunks(paths.chunks), cert, body.chapter)
    if not pool:
        where = f" in chapter {body.chapter}" if body.chapter is not None else ""
        raise WebError(400, f"no {cert} sections{where}. Try another chapter or leave out chapter.")
    examples = style_pool(paths.exams, cert)
    real = get_client(client)
    usage = new_usage()
    count = body.count if body.count is not None else DEFAULT_COUNT
    made, attempts, rejects = generate_questions(real, pool, count, usage, rng, examples)
    if not made:
        raise WebError(502, f"no question passed the checks ({attempts} attempts). Try again.")
    questions = [cert_question(raw) for raw in made]
    return questions, len(rejects), cost_usd(usage)


def cert_question(raw: dict) -> dict:
    """Return a generated question in the quiz's internal shape (options as a letter map)."""
    return {"text": raw["question"], "options": dict(zip(LETTERS, raw["options"])), "pick": 1,
            "correct": [raw["correct"]], "explanation": raw["explanation"],
            "evidence": raw["evidence"], "citation": raw["citation"]}


def exam_questions(body: QuizStartBody, paths: Paths, rng) -> list[dict]:
    """Return the real exam questions to serve, in exam order or shuffled. No Claude call."""
    require_file(paths.exams, EXAMS_HELP)
    try:
        rows = exam_rows(load_exam_rows(paths.exams), body.exam)
    except ExamQuizError as error:
        raise WebError(400, str(error)) from error
    chooser = rng if rng is not None else random
    chosen = choose_questions(rows, body.count, body.shuffle, chooser)
    return [{"text": row["question"], "options": row["options"], "pick": row["pick"],
             "correct": row["correct"], "explanation": None, "evidence": None, "citation": None}
            for row in chosen]


def number_questions(questions: list[dict]) -> list[dict]:
    """Give each question its quiz number, 1 to total, in the order it will be served."""
    return [{"number": number, **question} for number, question in enumerate(questions, start=1)]


def find_question(quiz: Quiz, number: int) -> dict:
    """Return the question with this number. Raise a 404 error if there is none."""
    for question in quiz.questions:
        if question["number"] == number:
            return question
    raise WebError(404, f"no question number {number} in this quiz")


def clean_letters(letters: list[str], question: dict) -> list[str]:
    """Return the typed letters, lower case and sorted. Raise a 400 error if the shape is wrong."""
    cleaned = [letter.strip().lower() for letter in letters]
    valid = (len(cleaned) == question["pick"] and len(set(cleaned)) == len(cleaned)
             and all(letter in question["options"] for letter in cleaned))
    if not valid:
        choices = ", ".join(question["options"])
        raise WebError(400, f"question {question['number']} needs {question['pick']} different "
                            f"letter(s) from {choices}")
    return sorted(cleaned)


def grade(quiz: Quiz, body: AnswerBody) -> dict:
    """Grade one answer. The first answer to a question counts; a repeat returns the first result."""
    question = find_question(quiz, body.number)
    letters = clean_letters(body.letters, question)
    if body.number not in quiz.results:
        quiz.results[body.number] = {
            "right": score(letters, question["correct"]),
            "correct": question["correct"],
            "explanation": question["explanation"],
            "evidence": question["evidence"],
            "citation": question["citation"],
        }
    return quiz.results[body.number]


def quiz_status(quiz: Quiz) -> dict:
    """Return answered, right and total for the quiz. In exam mode, PASS or FAIL once every question is answered."""
    results = list(quiz.results.values())
    total = len(quiz.questions)
    verdict = None
    if quiz.mode == "exam" and len(results) == total:
        passed = summarize([{"right": row["right"]} for row in results])["passed"]
        verdict = PASS_WORD if passed else FAIL_WORD
    return {"answered": len(results), "right": sum(row["right"] for row in results),
            "total": total, "verdict": verdict}


def exam_check_summary(paths: Paths) -> dict:
    """Return the per-exam summary of the saved exam check results. Never runs a new check."""
    require_file(paths.results, RESULTS_HELP)
    groups: dict[str, list[dict]] = {}
    for row in read_rows(paths.results):
        groups.setdefault(row["exam_id"], []).append(row)
    return {"exams": [{"exam_id": exam_id, **summarize(group)} for exam_id, group in groups.items()]}


def exam_ids(paths: Paths) -> dict:
    """Return the exam ids in exams.jsonl, in file order, without repeats."""
    require_file(paths.exams, EXAMS_HELP)
    return {"exams": list(dict.fromkeys(row["exam_id"] for row in read_rows(paths.exams)))}


def ask(body: AskBody, client, paths: Paths) -> dict:
    """Answer a question from the syllabi and return {answer, citations, covered, cost_usd}."""
    if not tokenize(body.question):
        raise WebError(400, "the question is empty")
    try:
        resolve_cert(body.cert)
    except SearchError as error:
        raise WebError(400, str(error)) from error
    require_file(paths.chunks, CHUNKS_HELP)
    recorder = RecordingClient(get_client(client))
    try:
        result = answer(body.question, body.cert, client=recorder, path=paths.chunks)
    except SearchError as error:
        raise WebError(400, str(error)) from error
    except AnswerError as error:
        raise WebError(502, str(error)) from error
    return {**result, "cost_usd": cost_usd(recorder.usage)}


def first_error_message(error: RequestValidationError) -> str:
    """Return the request problems as one readable line."""
    return "; ".join(f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                     for item in error.errors())


def create_app(client=None, paths: Paths = Paths(), rng=None) -> FastAPI:
    """Return the FastAPI app. Tests pass a fake client, small paths and a seeded rng.

    With no client, each Claude call uses a real Anthropic client (needs ANTHROPIC_API_KEY).
    """
    app = FastAPI(title="ISTQB study buddy", docs_url=None, redoc_url=None)
    quizzes: dict[str, Quiz] = {}

    @app.exception_handler(WebError)
    async def web_error(_request, error: WebError):
        """Return a WebError as JSON {error} with its status."""
        return JSONResponse({"error": error.message}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def bad_request(_request, error: RequestValidationError):
        """Return a bad request body as JSON {error} with status 400."""
        return JSONResponse({"error": f"bad request: {first_error_message(error)}"}, status_code=400)

    @app.exception_handler(SearchError)
    async def search_error(_request, error: SearchError):
        """Return a search problem as JSON {error} with status 400."""
        return JSONResponse({"error": str(error)}, status_code=400)

    @app.get("/", response_class=HTMLResponse)
    def get_page() -> str:
        """Serve the study page. It is one static HTML file with inline CSS and JavaScript."""
        return PAGE_PATH.read_text(encoding="utf-8")

    @app.get("/health")
    def health() -> dict:
        """Return {ok: true} while the server runs."""
        return {"ok": True}

    @app.post("/api/ask")
    def post_ask(body: AskBody) -> dict:
        """Answer a question with citations, and the cost of the Claude call."""
        return ask(body, client, paths)

    @app.post("/api/quiz/start")
    def post_quiz_start(body: QuizStartBody) -> dict:
        """Start a quiz and return its questions without answers, the quiz id and the cost."""
        check_start(body)
        if body.mode == "cert":
            questions, rejected, cost = cert_questions(body, client, paths, rng)
        else:
            questions, rejected, cost = exam_questions(body, paths, rng), 0, 0.0
        numbered = number_questions(questions)
        quiz_id = uuid.uuid4().hex
        quizzes[quiz_id] = Quiz(mode=body.mode, questions=numbered)
        return {"quiz_id": quiz_id, "total": len(numbered), "rejected": rejected,
                "questions": [public_question(q) for q in numbered], "cost_usd": cost}

    def known_quiz(quiz_id: str) -> Quiz:
        """Return the quiz with this id. Raise a 404 error if there is none."""
        if quiz_id not in quizzes:
            raise WebError(404, "no quiz with this id")
        return quizzes[quiz_id]

    @app.post("/api/quiz/{quiz_id}/answer")
    def post_quiz_answer(quiz_id: str, body: AnswerBody) -> dict:
        """Grade one answer and return right or wrong, the correct letters and, in cert mode, the explanation."""
        return grade(known_quiz(quiz_id), body)

    @app.get("/api/quiz/{quiz_id}")
    def get_quiz(quiz_id: str) -> dict:
        """Return how many questions are answered, how many are right, and PASS or FAIL for a finished exam."""
        return quiz_status(known_quiz(quiz_id))

    @app.get("/api/exams")
    def get_exams() -> dict:
        """List the exam ids that can be practised."""
        return exam_ids(paths)

    @app.get("/api/exam-check")
    def get_exam_check() -> dict:
        """Return the saved exam check scores per exam. Never runs a new check, because that costs money."""
        return exam_check_summary(paths)

    return app


def main() -> None:
    """Start the local server on 127.0.0.1 only."""
    uvicorn.run(create_app(), host=HOST, port=PORT)


if __name__ == "__main__":
    main()
