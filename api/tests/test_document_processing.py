"""Local document conversion and chunking for the knowledge base.

The PDF and Word fixtures are real files written with the same libraries the
processor reads with, so these exercise the actual parsers.
"""

from itertools import pairwise
from pathlib import Path

import pytest

from api.services.document_processing import (
    CHARS_PER_TOKEN,
    EmptyDocumentError,
    UnsupportedDocumentError,
    chunk_text,
    extract_text,
    process_document,
)

FORM_FEED = "\f"


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _pdf(path: Path, *pages: str) -> Path:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        font = writer._add_object(
            DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 18 Tf 72 700 Td ({text}) Tj ET".encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as handle:
        writer.write(handle)
    return path


def _docx(path: Path, paragraphs: list[str], table: list[list[str]] | None = None) -> Path:
    import docx

    document = docx.Document()
    for text in paragraphs:
        document.add_paragraph(text)
    if table:
        rows = document.add_table(rows=len(table), cols=len(table[0]))
        for row, values in zip(rows.rows, table):
            for cell, value in zip(row.cells, values):
                cell.text = value
    document.save(str(path))
    return path


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------


def test_pdf_text_is_extracted_page_by_page(tmp_path):
    path = _pdf(tmp_path / "doc.pdf", "First page opening line", "Second page closing line")

    text = extract_text(path)

    assert "First page opening line" in text and "Second page closing line" in text
    # Exactly one page break, between the two pages.
    assert text.count(FORM_FEED) == 1
    assert text.index("First") < text.index(FORM_FEED) < text.index("Second")


def test_word_text_includes_paragraphs_and_tables(tmp_path):
    path = _docx(
        tmp_path / "doc.docx",
        ["Opening paragraph.", "Second paragraph."],
        [["Plan", "Price"], ["Basic", "10"]],
    )

    text = extract_text(path)

    assert "Opening paragraph." in text and "Second paragraph." in text
    assert "Basic\t10" in text, "table cells are joined with tabs"


def test_html_keeps_readable_text_and_drops_scripts_and_styles(tmp_path):
    path = _write(
        tmp_path / "page.html",
        "<html><head><title>Ignore</title><style>body{color:red}</style></head>"
        "<body><h1>Heading</h1><p>First &amp; second.</p>"
        "<script>var ignored = 1;</script><p>Third.</p></body></html>",
    )

    text = extract_text(path)

    assert "Heading" in text and "First & second." in text and "Third." in text
    assert "color:red" not in text and "ignored" not in text and "Ignore" not in text


@pytest.mark.parametrize(
    "name, body",
    [
        ("notes.md", "# Title\n\n- one\n- two\n"),
        ("data.csv", "name,price\nbasic,10\n"),
        ("config.json", '{"a": 1}'),
        ("run.log", "line one\nline two\n"),
    ],
)
def test_plain_text_formats_are_read_as_is(tmp_path, name, body):
    text = extract_text(_write(tmp_path / name, body))

    assert text.split() == body.split()


def test_a_legacy_encoding_still_converts(tmp_path):
    path = tmp_path / "legacy.txt"
    path.write_bytes("caf\xe9 r\xe9sum\xe9".encode("latin-1"))

    assert extract_text(path) == "café résumé"


def test_an_unsupported_type_says_what_to_upload_instead(tmp_path):
    path = _write(tmp_path / "archive.zip", "PK\x03\x04not really")

    with pytest.raises(UnsupportedDocumentError) as caught:
        extract_text(path)

    assert ".zip" in str(caught.value) and "PDF" in str(caught.value)


def test_a_pdf_with_no_text_layer_is_reported_not_stored_empty(tmp_path):
    path = _pdf(tmp_path / "scan.pdf", "   ")

    with pytest.raises(EmptyDocumentError):
        process_document(path)

    with pytest.raises(EmptyDocumentError):
        process_document(_write(tmp_path / "blank.md", " \n\n\t\n"))


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------


def test_no_chunk_exceeds_the_token_limit():
    paragraph = " ".join(f"Sentence number {i} goes here." for i in range(120))
    text = "\n\n".join([paragraph] * 3)

    chunks = chunk_text(text, max_tokens=64)

    assert len(chunks) > 1
    assert all(chunk["token_count"] <= 64 for chunk in chunks)
    assert [chunk["chunk_index"] for chunk in chunks] == list(range(len(chunks)))
    joined = " ".join(chunk["chunk_text"] for chunk in chunks)
    assert "Sentence number 0 goes here." in joined and "Sentence number 119 goes here." in joined


def test_short_paragraphs_are_packed_whole_and_never_split():
    paragraphs = [f"Paragraph {i} is short." for i in range(6)]
    text = "\n\n".join(paragraphs)

    chunks = chunk_text(text, max_tokens=16)

    assert len(chunks) > 1, "six paragraphs do not fit one small chunk"
    for paragraph in paragraphs:
        homes = [chunk for chunk in chunks if paragraph in chunk["chunk_text"]]
        assert len(homes) == 1, f"{paragraph!r} was split across chunks or lost"
    assert all(chunk["token_count"] <= 16 for chunk in chunks)


def test_a_sentence_longer_than_a_chunk_is_split_by_window():
    run_on = "word " * 400

    chunks = chunk_text(run_on.strip(), max_tokens=20)

    assert len(chunks) > 1
    assert all(chunk["token_count"] <= 20 for chunk in chunks)
    assert all(c["chunk_text"] for c in chunks)
    assert " ".join(c["chunk_text"] for c in chunks).split() == run_on.split()


def test_overlap_repeats_the_end_of_one_chunk_at_the_start_of_the_next():
    text = "\n\n".join(" ".join(f"Paragraph {i} sentence {j}." for j in range(6)) for i in range(6))

    without = chunk_text(text, max_tokens=24)
    with_overlap = chunk_text(text, max_tokens=24, overlap_tokens=8)

    assert len(with_overlap) >= len(without)
    for previous, current in pairwise(with_overlap):
        tail_words = previous["chunk_text"].split()[-8:]
        # Some of the previous chunk's closing words open the next one.
        assert any(" ".join(tail_words[k:]) in current["chunk_text"] for k in range(6)), (
            previous["chunk_text"][-40:],
            current["chunk_text"][:40],
        )
    assert all(chunk["token_count"] <= 24 for chunk in with_overlap), "overlap stays inside the limit"


def test_a_page_break_ends_the_chunk_and_sets_the_next_page_number():
    text = f"Page one text.{FORM_FEED}Page two text.{FORM_FEED}Page three text."

    chunks = chunk_text(text, max_tokens=64)

    assert [c["chunk_text"] for c in chunks] == ["Page one text.", "Page two text.", "Page three text."]
    assert [c["chunk_metadata"]["page"] for c in chunks] == [1, 2, 3]


def test_a_page_break_does_not_carry_text_over_between_pages():
    text = f"Alpha paragraph is here.{FORM_FEED}Beta paragraph is here."

    chunks = chunk_text(text, max_tokens=64, overlap_tokens=64)

    assert chunks[1]["chunk_text"] == "Beta paragraph is here."
    assert chunks[0]["chunk_text"] == "Alpha paragraph is here."


def test_documents_without_pages_carry_no_page_metadata():
    assert chunk_text("Only paragraph.", max_tokens=64)[0]["chunk_metadata"] == {}


def test_token_count_is_approximated_from_length():
    chunk = chunk_text("a" * (CHARS_PER_TOKEN * 10), max_tokens=64)[0]

    assert chunk["token_count"] == 10


# ---------------------------------------------------------------------------
# The shape ingestion consumes
# ---------------------------------------------------------------------------


def test_full_document_mode_returns_text_and_no_chunks(tmp_path):
    path = _write(tmp_path / "a.md", "The whole document.\n\nSecond paragraph.")

    result = process_document(path, retrieval_mode="full_document")

    assert result["mode"] == "full_document"
    assert result["full_text"] == "The whole document.\n\nSecond paragraph."
    assert result["chunks"] == []
    assert result["docling_metadata"]["converter"] == "local"


def test_chunked_mode_returns_chunks_and_no_full_text(tmp_path):
    path = _pdf(tmp_path / "a.pdf", "Page one body text", "Page two body text")

    result = process_document(path, filename="a.pdf", content_type="application/pdf", max_tokens=32)

    assert result["mode"] == "chunked" and result["full_text"] is None
    assert [c["chunk_metadata"]["page"] for c in result["chunks"]] == [1, 2]
    for chunk in result["chunks"]:
        assert set(chunk) == {"chunk_text", "chunk_index", "token_count", "chunk_metadata"}
