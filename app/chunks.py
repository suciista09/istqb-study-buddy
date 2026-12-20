"""Split syllabus text into one chunk per numbered section.

This module works on plain text only (one string per page), so it can be
tested without the PDFs. Reading the PDFs lives in app/ingest.py.
"""

import math
import re
from collections import Counter

MAX_WORDS = 800
HEADING = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(\S.*?)\s*$")
DOT_LEADER = re.compile(r"\.{4,}|…")
TOC_LINE = re.compile(r"\.{4,}.*\d+\s*$")
PAGE_FOOTER = re.compile(r"Page \d+ of \d+|^©")
BAD_TITLE_ENDINGS = (".", ":", ",", ";")
BACK_MATTER = re.compile(
    r"(references|list of abbreviations|ai-specific terms|glossary|index"
    r"|trademarks|appendix|release notes)\b",
    re.IGNORECASE,
)


def parse_heading(line: str) -> tuple[str, str] | None:
    """Return (section, title) if the line is a real section heading, else None.

    Rejects table-of-contents lines (dot leaders), numbered list items that
    read like sentences, and lowercase continuations.
    """
    match = HEADING.match(line)
    if not match:
        return None
    number, title = match.groups()
    if DOT_LEADER.search(title) or title.endswith(BAD_TITLE_ENDINGS):
        return None
    if ". " in title or len(title.split()) > 15:
        return None
    if not title[0].isupper():
        return None
    return number, title


def continues_order(number: str, last_chapter: int | None) -> bool:
    """Return True if a heading's chapter fits the order so far.

    The first heading is chapter 0 or 1. After that a heading stays in its
    chapter or moves on to the next one. This rejects stray numbers such as
    a wrapped list item "2. To certification bodies" in the front matter.
    """
    chapter = int(number.split(".")[0])
    if last_chapter is None:
        return chapter in (0, 1)
    return chapter in (last_chapter, last_chapter + 1)


def is_back_matter(line: str) -> bool:
    """Return True if a numbered line starts the references or appendix part."""
    match = HEADING.match(line)
    if not match or DOT_LEADER.search(match.group(2)):
        return False
    return bool(BACK_MATTER.match(match.group(2)))


def page_lines(pages: list[str]) -> list[tuple[int, str]]:
    """Return (page number, line) pairs, without page footers or running headers.

    A running header is a short line that shows up on most pages.
    Page numbers start at 1.
    """
    per_page = [[line.strip() for line in text.splitlines() if line.strip()] for text in pages]
    counts = Counter(line for lines in per_page for line in set(lines))
    repeated = {
        line
        for line, count in counts.items()
        if len(pages) >= 3 and count * 2 > len(pages) and len(line.split()) <= 6
    }
    return [
        (number, line)
        for number, lines in enumerate(per_page, start=1)
        for line in lines
        if line not in repeated and not PAGE_FOOTER.search(line)
    ]


def collect_candidates(lines: list[tuple[int, str]]) -> list[dict]:
    """Return every heading in the body, each with the words that follow it.

    Skips the table of contents (every page up to the last one with dot
    leaders) and stops at the references or appendix part. Text before the
    first heading (cover, copyright, revision history) is ignored.
    """
    body_start = max((page for page, line in lines if TOC_LINE.search(line)), default=0)
    candidates: list[dict] = []
    last_chapter: int | None = None
    for page, line in lines:
        if page <= body_start:
            continue
        if is_back_matter(line):
            break
        parsed = parse_heading(line)
        if parsed and continues_order(parsed[0], last_chapter):
            number, title = parsed
            last_chapter = int(number.split(".")[0])
            candidates.append({"number": number, "title": title, "page": page, "words": []})
        elif candidates:
            candidates[-1]["words"].extend((page, word) for word in line.split())
    return candidates


def merge_sections(candidates: list[dict]) -> list[dict]:
    """Join repeated headings of one section number, keeping first-seen order.

    The chapter overviews and the body both name the same sections, so a
    section's text can be spread over several headings. Its words are joined
    in document order under the first heading.
    """
    merged: dict[str, dict] = {}
    for candidate in candidates:
        if candidate["number"] in merged:
            merged[candidate["number"]]["words"].extend(candidate["words"])
        else:
            merged[candidate["number"]] = {**candidate, "words": list(candidate["words"])}
    return sorted(merged.values(), key=lambda section: section_key(section["number"]))


def section_key(number: str) -> tuple[int, ...]:
    """Sort key so that 1.2 comes before 1.10 and 1.1 before 1.1.1."""
    return tuple(int(part) for part in number.split("."))


def split_words(words: list[tuple[int, str]]) -> list[list[tuple[int, str]]]:
    """Split a section's words into the fewest even parts of at most MAX_WORDS."""
    if len(words) <= MAX_WORDS:
        return [words]
    parts = math.ceil(len(words) / MAX_WORDS)
    size = math.ceil(len(words) / parts)
    return [words[start:start + size] for start in range(0, len(words), size)]


def make_chunks(cert: str, version: str, sections: list[dict]) -> list[dict]:
    """Turn the merged sections into chunk dicts with the fields the study app needs."""
    chunks = []
    for section in sections:
        for part in split_words(section["words"]):
            chunks.append({
                "cert": cert,
                "syllabus_version": version,
                "section": section["number"],
                "title": section["title"],
                "page": part[0][0] if part else section["page"],
                "text": " ".join(word for _, word in part),
            })
    return chunks


def chunk_syllabus(pages: list[str], cert: str, version: str) -> list[dict]:
    """Return the section chunks for one syllabus, given the text of each page.

    Table of contents, revision history, copyright and references produce no
    chunks. Sections longer than MAX_WORDS are split, keeping the same section.
    """
    candidates = collect_candidates(page_lines(pages))
    return make_chunks(cert, version, merge_sections(candidates))
