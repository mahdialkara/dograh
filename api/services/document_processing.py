"""Convert an uploaded document to text and split it into chunks, on this server.

Knowledge-base ingestion used to send the file to Dograh's cloud for
conversion and chunking. Everything happens here now: the text is extracted
with a local parser and split along paragraph and sentence boundaries, and
the result has the same shape the caller always consumed, so embedding and
storage are unchanged.

Supported: PDF, Word (.docx), and plain-text formats (Markdown, CSV, JSON,
HTML, XML, logs and the like). Anything else is reported as unsupported
rather than stored empty.
"""

from __future__ import annotations

import math
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar

# Token counting is approximated: no tokenizer is bundled and the chunk limit
# only needs to be roughly honoured for embeddings and prompts.
CHARS_PER_TOKEN = 4
# A paragraph may run this far past the target before it is force-split, so
# short documents are not cut into fragments.
OVERSIZE_TOLERANCE = 1.25

PLAIN_TEXT_SUFFIXES = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".csv",
        ".tsv",
        ".json",
        ".jsonl",
        ".log",
        ".rst",
        ".yaml",
        ".yml",
        ".ini",
        ".toml",
    }
)
MARKUP_SUFFIXES = frozenset({".html", ".htm", ".xhtml", ".xml"})
SUPPORTED_SUFFIXES = frozenset({".pdf", ".docx"}) | PLAIN_TEXT_SUFFIXES | MARKUP_SUFFIXES

_PAGE_BREAK = "\f"
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"'“‘A-Z0-9])")
_WHITESPACE = re.compile(r"[ \r\f\v]+")
_TABS = re.compile(r"\t+")


class UnsupportedDocumentError(ValueError):
    """The file type cannot be converted to text here."""


class EmptyDocumentError(ValueError):
    """The file converted, but holds no readable text."""


class _TextOnly(HTMLParser):
    """Collect the readable text of a markup document."""

    _skipped: ClassVar[set[str]] = {"script", "style", "head", "noscript", "template"}
    _block: ClassVar[set[str]] = {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "section",
        "article",
        "table",
        "ul",
        "ol",
        "blockquote",
        "pre",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._open_skipped = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self._skipped:
            self._open_skipped += 1
        elif tag in self._block:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append("\t")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._skipped and self._open_skipped:
            self._open_skipped -= 1
        elif tag in self._block:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._open_skipped:
            self.parts.append(data)


def _decode(raw: bytes) -> str:
    """Text of a byte string, honouring a UTF-16 byte-order mark."""
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16-be", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _clean(text: str) -> str:
    """Collapse spacing to one paragraph per block.

    Blank lines become paragraph breaks. A line holding a form feed marks the
    end of a PDF page and is kept as its own block: chunking counts pages from
    it and attributes each chunk to the one it starts on. (A form feed counts
    as whitespace to ``strip``, hence the explicit test.)
    """
    blocks: list[str] = []
    for raw_line in text.split("\n"):
        if _PAGE_BREAK in raw_line:
            blocks.append(_PAGE_BREAK)
            continue
        # One tab survives: it is how table rows keep their cells apart.
        line = _TABS.sub("\t", _WHITESPACE.sub(" ", raw_line)).strip()
        if line:
            blocks.append(line)
    return "\n\n".join(blocks).strip()


def _pdf_pages(file_path: Path) -> list[str]:
    from pypdf import PdfReader

    pages = []
    for page in PdfReader(str(file_path)).pages:
        pages.append(page.extract_text() or "")
    return pages


def _docx_text(file_path: Path) -> str:
    import docx

    document = docx.Document(str(file_path))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append("\t".join(cell.text for cell in row.cells))
    return "\n".join(part for part in parts if part.strip())


def extract_text(file_path: str | Path, filename: str | None = None) -> str:
    """The document's text. Paragraphs are separated by blank lines; PDF pages
    additionally end with a form feed, which chunking turns into a page number.
    """
    path = Path(file_path)
    suffix = (Path(filename or path.name).suffix or path.suffix).lower()
    if suffix == ".pdf":
        pages = _pdf_pages(path)
        return _clean(f"\n\n{_PAGE_BREAK}\n\n".join(page.strip() for page in pages).strip())
    if suffix == ".docx":
        return _clean(_docx_text(path))
    if suffix in MARKUP_SUFFIXES:
        parser = _TextOnly()
        parser.feed(_decode(path.read_bytes()))
        return _clean("".join(parser.parts))
    if suffix in PLAIN_TEXT_SUFFIXES:
        return _clean(_decode(path.read_bytes()))
    raise UnsupportedDocumentError(
        f"{suffix or 'This file type'} files are not supported. "
        "Upload a PDF, Word document, or a text file such as Markdown, CSV or HTML."
    )


def _split_long(text: str, limit: int) -> list[str]:
    """Pieces at most ``limit`` characters: by sentence first, then by window."""
    pieces: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) <= limit:
            if pieces and len(pieces[-1]) + len(sentence) + 1 <= limit:
                pieces[-1] = f"{pieces[-1]} {sentence}"
            else:
                pieces.append(sentence)
        else:
            # A sentence longer than the limit (a table, a run-on): fixed windows.
            for start in range(0, len(sentence), limit):
                window = sentence[start : start + limit].strip()
                if window:
                    pieces.append(window)
    return pieces


def _pack(units: list[str], limit: int) -> list[str]:
    """Greedily join units while the result stays within the limit."""
    packed: list[str] = []
    for unit in units:
        if packed and len(packed[-1]) + 2 + len(unit) <= limit:
            packed[-1] = f"{packed[-1]}\n\n{unit}"
        else:
            packed.append(unit)
    return packed


def chunk_text(text: str, *, max_tokens: int = 128, overlap_tokens: int = 0) -> list[dict]:
    """Split text into chunks of at most ``max_tokens`` tokens (approximated).

    Paragraphs are kept whole where they fit. One longer than a whole chunk is
    split by sentence, and a sentence longer than a chunk by fixed windows.
    A PDF page break always ends the chunk before it, and each chunk records
    the page it starts on. ``overlap_tokens`` repeats the end of the previous
    chunk at the start of the next, within the same size limit.
    """
    target = max(1, max_tokens) * CHARS_PER_TOKEN
    overlap = max(0, min(overlap_tokens, max_tokens // 2)) * CHARS_PER_TOKEN

    chunks: list[str] = []
    pages: list[int] = []
    state = {"page": 1, "current": "", "only_tail": True}

    def emit() -> str:
        """Close the current chunk and return its text."""
        body, state["current"], state["only_tail"] = state["current"].strip(), "", True
        if body:
            chunks.append(body)
            pages.append(state["page"])
        return body

    def start_with_tail(previous: str) -> None:
        """Begin the next chunk with the last words of the previous one."""
        tail = previous[-overlap:] if overlap and previous else ""
        cut = tail.find(" ")
        tail = (tail[cut + 1 :] if cut >= 0 else tail).strip()
        if tail:
            state["current"], state["only_tail"] = tail, True

    # Paragraphs in order, with each page break as a unit of its own. A form
    # feed strips away like any whitespace, so split on it before trimming.
    units: list[str] = []
    for block in text.split("\n\n"):
        for position, part in enumerate(block.split(_PAGE_BREAK)):
            if position:
                units.append(_PAGE_BREAK)
            if part.strip():
                units.append(part.strip())

    for unit in units:
        if unit == _PAGE_BREAK:
            emit()
            state["page"] += 1
            continue
        # A long paragraph is cut into half-size pieces, so the carry-over
        # from the previous chunk still fits beside the first of them.
        for piece in [unit] if len(unit) <= target else _split_long(unit, target // 2):
            piece = piece.strip()
            if not piece:
                continue
            current = state["current"]
            if current and len(current) + 2 + len(piece) > target:
                if state["only_tail"]:
                    # The carry-over leaves no room: drop it rather than repeat it.
                    state["current"], current = "", ""
                else:
                    start_with_tail(emit())
                    current = state["current"]
                    if len(current) + 2 + len(piece) > target:
                        state["current"], current = "", ""
            state["current"] = f"{current}\n\n{piece}" if current else piece
            state["only_tail"] = False
    emit()

    has_pages = state["page"] > 1
    return [
        {
            "chunk_text": body,
            "chunk_index": index,
            "token_count": math.ceil(len(body) / CHARS_PER_TOKEN),
            # The page the chunk starts on, for documents that have pages.
            "chunk_metadata": {"page": pages[index]} if has_pages else {},
        }
        for index, body in enumerate(chunks)
    ]


def process_document(
    file_path: str | Path,
    *,
    filename: str | None = None,
    content_type: str | None = None,
    retrieval_mode: str = "chunked",
    max_tokens: int = 128,
    chunk_overlap_tokens: int = 0,
) -> dict:
    """Convert and chunk a document locally.

    Returns the shape ingestion always consumed: ``full_text`` in
    ``full_document`` mode, otherwise ``chunks``; ``docling_metadata`` names
    the converter so stored documents say where their text came from.
    """
    text = extract_text(file_path, filename)
    if not text.strip():
        raise EmptyDocumentError(
            "No readable text was found in this document. Scanned PDFs need "
            "to be OCR'd first; upload the text version."
        )
    metadata = {"converter": "local", "producer": None, "format": (Path(filename or file_path).suffix.lstrip(".") or "txt").lower()}
    if retrieval_mode == "full_document":
        return {"mode": "full_document", "full_text": text, "chunks": [], "docling_metadata": metadata}
    return {
        "mode": "chunked",
        "full_text": None,
        "chunks": chunk_text(text, max_tokens=max_tokens, overlap_tokens=chunk_overlap_tokens),
        "docling_metadata": metadata,
    }


__all__ = [
    "CHARS_PER_TOKEN",
    "SUPPORTED_SUFFIXES",
    "EmptyDocumentError",
    "UnsupportedDocumentError",
    "chunk_text",
    "extract_text",
    "process_document",
]
