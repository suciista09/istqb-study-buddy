"""Read the syllabus PDFs in data/raw/ and write data/processed/chunks.jsonl.

Run with: uv run python -m app.ingest
Needs the PDFs first: uv run python -m app.download
"""

import json
import sys
from pathlib import Path

from pypdf import PdfReader

from app.chunks import chunk_syllabus

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "data" / "sources.json"
RAW_DIR = ROOT / "data" / "raw"
OUT_PATH = ROOT / "data" / "processed" / "chunks.jsonl"


def read_pdf_pages(path: Path) -> list[str]:
    """Return the extracted text of each page of a PDF, in order."""
    reader = PdfReader(str(path))
    return [page.extract_text() or "" for page in reader.pages]


def ingest(entries: list[dict], raw_dir: Path, out_path: Path, reader=read_pdf_pages) -> int:
    """Chunk every syllabus entry and write one JSON line per chunk. Return an exit code."""
    chunks: list[dict] = []
    missing: list[str] = []
    for entry in entries:
        if entry["kind"] != "syllabus":
            continue
        pdf = raw_dir / f"{entry['id']}.pdf"
        if not pdf.exists():
            print(f"{entry['id']}: missing {pdf.name}, run app.download first")
            missing.append(entry["id"])
            continue
        found = chunk_syllabus(reader(pdf), entry["cert"], entry["version"])
        print(f"{entry['id']}: {len(found)} chunks")
        chunks.extend(found)
    if missing:
        return 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        for chunk in chunks:
            handle.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    print(f"wrote {len(chunks)} chunks to {out_path}")
    return 0


def main() -> int:
    """Ingest the syllabi listed in data/sources.json."""
    entries = json.loads(SOURCES.read_text(encoding="utf-8"))
    return ingest(entries, RAW_DIR, OUT_PATH)


if __name__ == "__main__":
    sys.exit(main())
