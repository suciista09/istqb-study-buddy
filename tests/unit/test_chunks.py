from app.chunks import MAX_WORDS, chunk_syllabus, parse_heading

TOC_PAGE = "\n".join([
    "Table of Contents",
    "1. Fundamentals of Testing ........................ 5",
    "1.1 What is Testing? ............................. 5",
    "2. Testing Throughout the Lifecycle ............... 9",
])


def body_page(*lines: str) -> str:
    return "\n".join(lines)


def test_toc_lines_create_no_chunks():
    pages = [TOC_PAGE, body_page("1. Fundamentals of Testing", "1.1 What is Testing?", "Testing finds defects.")]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    assert [c["section"] for c in chunks] == ["1", "1.1"]
    assert chunks[1]["text"] == "Testing finds defects."


def test_each_heading_gets_a_chunk_with_all_fields():
    pages = [body_page("1.2 Why is Testing Necessary?", "Testing reduces risk.", "1.3 Principles", "Some text.")]
    chunks = chunk_syllabus(pages, "CT-AI", "2.0")
    assert chunks == [
        {"cert": "CT-AI", "syllabus_version": "2.0", "section": "1.2",
         "title": "Why is Testing Necessary?", "page": 1, "text": "Testing reduces risk."},
        {"cert": "CT-AI", "syllabus_version": "2.0", "section": "1.3",
         "title": "Principles", "page": 1, "text": "Some text."},
    ]


def test_long_section_is_split_and_keeps_its_section_number():
    words = " ".join(f"w{i}" for i in range(MAX_WORDS * 2 + 10))
    pages = [body_page("1.1 Long Section", words)]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    assert len(chunks) == 3
    assert {c["section"] for c in chunks} == {"1.1"}
    assert all(len(c["text"].split()) <= MAX_WORDS for c in chunks)
    assert " ".join(c["text"] for c in chunks) == words


def test_references_and_back_matter_create_no_chunks():
    pages = [body_page(
        "1.1 Last Section", "Body text.",
        "4 References", "Standards list here.",
        "5 Appendix A Learning Objectives", "K1 X",
    )]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    assert [c["section"] for c in chunks] == ["1.1"]
    assert chunks[0]["text"] == "Body text."


def test_overview_heading_repeated_in_body_is_merged_not_duplicated():
    pages = [
        body_page("1 Chapter", "1.1 Overview Name", "1.2 Other"),
        body_page("1.1 Overview Name", "Real body text."),
    ]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    sections = [c["section"] for c in chunks]
    assert sections.count("1.1") == 1
    assert [c for c in chunks if c["section"] == "1.1"][0]["text"] == "Real body text."


def test_numbered_list_items_are_not_headings():
    pages = [body_page(
        "1 Principles",
        "1. Testing shows the presence, not the absence of defects.",
        "2. Exhaustive testing is impossible. Testing everything is not feasible.",
    )]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    assert [c["section"] for c in chunks] == ["1"]
    assert "Exhaustive testing" in chunks[0]["text"]


def test_page_footers_and_running_headers_are_removed():
    footer = "v4.0.1 Page {n} of 3 2024-09-15"
    pages = [
        body_page("Certified Tester", "1.1 First", "Alpha text.", footer.format(n=1)),
        body_page("Certified Tester", "Beta text.", footer.format(n=2)),
        body_page("Certified Tester", "Gamma text.", footer.format(n=3)),
    ]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    assert chunks[0]["text"] == "Alpha text. Beta text. Gamma text."


def test_chapter_order_rejects_stray_numbers_in_front_matter():
    pages = [body_page(
        "0 Introduction",
        "2. To certification bodies, to derive examination questions",
        "1 Chapter One",
    )]
    chunks = chunk_syllabus(pages, "CTFL", "4.0.1")
    assert [c["section"] for c in chunks] == ["0", "1"]


def test_parse_heading_accepts_titles_and_rejects_sentences():
    assert parse_heading("1.1. What is Testing?") == ("1.1", "What is Testing?")
    assert parse_heading("1.1 Introduction to AI") == ("1.1", "Introduction to AI")
    assert parse_heading("1. Identify sensitive attributes for the model.") is None
    assert parse_heading("1.1.1 Some title .......... 14") is None
