"""Download the source PDFs listed in data/sources.json into data/raw/.

Run with: uv run python -m app.download
Each entry is saved as data/raw/<id>.pdf. Existing files are skipped.
"""

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "data" / "sources.json"
RAW_DIR = ROOT / "data" / "raw"
PDF_MAGIC = b"%PDF"
TIMEOUT_SECONDS = 60


def load_sources(path: Path = SOURCES) -> list[dict]:
    """Return the list of source entries from the sources JSON file."""
    return json.loads(path.read_text(encoding="utf-8"))


def fetch(url: str) -> bytes:
    """Return the response body for a URL. Raises on network errors."""
    request = urllib.request.Request(url, headers={"User-Agent": "study-buddy-downloader"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def is_pdf(data: bytes) -> bool:
    """Return True if the bytes start with the PDF signature."""
    return data.startswith(PDF_MAGIC)


def download_one(entry: dict, raw_dir: Path = RAW_DIR, fetcher=fetch) -> str:
    """Download one source. Return 'downloaded' or 'skipped'; raise if it fails."""
    target = raw_dir / f"{entry['id']}.pdf"
    if target.exists():
        return "skipped"
    data = fetcher(entry["url"])
    if not is_pdf(data):
        raise ValueError("response is not a PDF")
    raw_dir.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return "downloaded"


def download_all(entries: list[dict], raw_dir: Path = RAW_DIR, fetcher=fetch) -> list[str]:
    """Download every entry, keep going after failures, and return the failed ids."""
    failed = []
    for entry in entries:
        try:
            status = download_one(entry, raw_dir, fetcher)
            print(f"{entry['id']}: {status}")
        except Exception as error:  # one bad file must not stop the rest
            print(f"{entry['id']}: failed ({error})")
            failed.append(entry["id"])
    return failed


def main() -> int:
    """Download all sources. Return 0 on success, 1 if any file failed."""
    failed = download_all(load_sources())
    if failed:
        print(f"failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
