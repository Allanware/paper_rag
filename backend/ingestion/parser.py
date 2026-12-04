from __future__ import annotations

import gc
import logging
import multiprocessing
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# Monkey-patch PdfHyperlink to accept bare URLs (e.g. www.example.com)
# before any Docling import triggers model validation.
from docling_core.types.doc.page import PdfHyperlink as _PdfHyperlink
_PdfHyperlink.model_fields["uri"].annotation = Optional[str]
_PdfHyperlink.model_rebuild(force=True)

from docling.datamodel.base_models import InputFormat
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.pipeline_options import (
    PdfPipelineOptions,
    TableFormerMode,
    TableStructureOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc import (
    SectionHeaderItem,
    TableItem,
    TextItem,
)

logger = logging.getLogger(__name__)

# Matches DOI patterns in raw PDF bytes (metadata, XMP, or early text)
_DOI_BYTES_RE = re.compile(rb"(10\.\d{4,9}/[A-Za-z0-9._\-;()/]+[A-Za-z0-9])")


def extract_doi_from_raw_pdf(pdf_path: Path) -> str | None:
    """Try to extract a DOI from raw PDF bytes without full parsing (~1ms).

    Reads the first 200 KB looking for DOI patterns in PDF metadata, XMP,
    or hyperlink annotations.  Returns the first clean DOI found, or None.
    """
    try:
        with open(pdf_path, "rb") as f:
            raw = f.read(200_000)
        match = _DOI_BYTES_RE.search(raw)
        if match:
            doi = match.group(1).decode("ascii", errors="ignore").strip()
            # Strip PDF metadata artifacts — raw bytes often contain entries
            # like "/doi(10.1038/xxx)/Author(..." where ")/" is a PDF
            # dictionary delimiter.  Valid DOIs never contain ")/".
            doi = doi.split(")/")[0]
            doi = doi.rstrip(".)")
            return doi
    except Exception as e:
        logger.debug("extract_doi_from_raw_pdf failed for %s: %s", pdf_path, e)
    return None


@dataclass
class ParsedDocument:
    title: str
    sections: list[dict] = field(default_factory=list)
    # Each section: {"text": str, "section_path": str, "chunk_type": "text"|"table"|"figure_caption"}
    metadata: dict = field(default_factory=dict)
    error: str | None = None


_GLYPH_RE = re.compile(r"/C(\d{1,3})")
_GLYPH_RUN_RE = re.compile(r"(?:/C\d{1,3}){3}")
# Non-ASCII codes seen in 10.1038/sj.neo.7900077: TeX math fonts and StandardEncoding dashes
_GLYPH_EXTRA = {0: "–", 2: "×", 22: "μ", 28: "τ", 139: "±", 177: "–", 208: "—"}


def decode_glyph_names(text: str) -> str:
    """Decode text from PDFs without a character map, which Docling returns as glyph codes ("/C68/C105" = "Di")."""
    if not _GLYPH_RUN_RE.search(text):
        return text
    return _GLYPH_RE.sub(lambda m: chr(n) if 32 <= (n := int(m.group(1))) <= 126 else _GLYPH_EXTRA.get(n, "�"), text)


# docling-parse emits ligature glyphs by name ("pro /uniFB01 les" for "profiles") in PDFs whose ligatures sit
# in a separate subfont, and puts each one on its own line, so the spaces around the name are mostly fake.
_LIGATURE_RE = re.compile(r"([^\W\d_]*)( ?)/uni(FB0[0-6])( ?)([^\W\d_]*)")
_UNI_RE = re.compile(r"/uni([0-9A-Fa-f]{4})")


def pdf_vocabulary(pdf_path) -> tuple[Counter, Counter]:
    """Word and word-pair counts of the PDF's own text layer, which pypdfium2 reads with correct ligatures."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        text = "\n".join(page.get_textpage().get_text_range() for page in pdf)
    finally:
        pdf.close()
    text = re.sub("\ufffe\r?\n?|[-\x02\xad]\r?\n(?=[a-z])", "", text)  # pdfium marks soft line breaks with U+FFFE
    words = re.findall(r"[^\W\d_]+", text.lower())
    return Counter(words), Counter(zip(words, words[1:]))


def decode_ligatures(text: str, words: Counter, pairs: Counter) -> str:
    """Rebuild words around ligature glyph names as plain letters, using the PDF's own vocabulary."""
    def join(m: re.Match) -> str:
        left, space_before, code, space_after, right = m.groups()
        lig = unicodedata.normalize("NFKC", chr(int(code, 16)))  # ﬁ -> fi, so BM25 matches "fluorescence"
        whole = (left + lig + right).lower()
        # the space before is real only when the PDF has "left right" more often than the joined word
        glue = not space_before or (left and (words[whole] > pairs[(left.lower(), (lig + right).lower())]
                                              or not (words[whole] or pairs[(left.lower(), (lig + right).lower())]
                                                      or words[left.lower()])))
        keep_after = space_after and right and not words[(lig + right).lower()] and not words[whole] \
            and words[right.lower()]
        return left + ("" if glue else space_before) + lig + (space_after if keep_after else "") + right
    text = _LIGATURE_RE.sub(join, text)
    return _UNI_RE.sub(lambda m: unicodedata.normalize("NFKC", chr(int(m.group(1), 16))), text)


def decode_doc_glyphs(doc, pdf_path=None) -> None:
    """Decode glyph names in place in every text item and table cell of a DoclingDocument."""
    cells = [cell for table in doc.tables for cell in table.data.table_cells]
    vocab = None
    for t in [*doc.texts, *cells]:
        t.text = decode_glyph_names(t.text)
        if "/uni" in t.text and pdf_path is not None:
            vocab = vocab or pdf_vocabulary(pdf_path)
            t.text = decode_ligatures(t.text, *vocab)


def _build_section_path(headings: list[str]) -> str:
    """Build a section path from heading hierarchy: 'Methods > Cell Culture'."""
    return " > ".join(headings) if headings else "Body"


def _extract_document_content(result, pdf_path: Path | None = None) -> ParsedDocument:
    """Extract structured content from a Docling ConversionResult."""
    doc = result.document
    decode_doc_glyphs(doc, pdf_path)

    # Extract title: Docling uses 'name' on DoclingDocument
    title = ""
    if hasattr(doc, "name") and doc.name:
        title = doc.name if isinstance(doc.name, str) else str(doc.name)

    _REFERENCES_RE = re.compile(r"^(references|bibliography|works cited|cited literature)$", re.IGNORECASE)

    sections: list[dict] = []
    current_headings: list[str] = []
    in_references = False

    for item, level in doc.iterate_items():
        if isinstance(item, SectionHeaderItem):
            # Adjust heading stack to current level
            while len(current_headings) >= level:
                current_headings.pop()
            current_headings.append(item.text)
            # Stop collecting content once we hit a references section
            if level == 1 and _REFERENCES_RE.match(item.text.strip()):
                in_references = True
            elif level == 1:
                in_references = False
        elif in_references:
            continue
        elif isinstance(item, TextItem):
            # Check if it's a heading by examining the item label (fallback)
            label = getattr(item, "label", "")
            if label and "heading" in str(label).lower():
                while len(current_headings) >= level:
                    current_headings.pop()
                current_headings.append(item.text)
                if level == 1 and _REFERENCES_RE.match(item.text.strip()):
                    in_references = True
                elif level == 1:
                    in_references = False
            else:
                text = item.text.strip()
                if text:
                    sections.append({
                        "text": text,
                        "section_path": _build_section_path(current_headings),
                        "chunk_type": "text",
                    })
        elif isinstance(item, TableItem):
            try:
                df = item.export_to_dataframe(doc=doc)
                md = df.to_markdown()
                sections.append({
                    "text": md,
                    "section_path": _build_section_path(current_headings),
                    "chunk_type": "table",
                })
            except Exception:
                pass  # skip tables that fail to export

    # Extract figure captions from pictures
    if hasattr(doc, "pictures"):
        for pic in doc.pictures:
            # PictureItem.captions is a list of RefItem; resolve through the doc
            caption_text = ""
            captions = getattr(pic, "captions", None)
            if captions:
                for ref_item in captions:
                    cref = getattr(ref_item, "cref", None)
                    if cref:
                        try:
                            # Resolve the cross-reference to get the actual text item
                            resolved = doc.texts.get(cref) if hasattr(doc.texts, "get") else None
                            if resolved and hasattr(resolved, "text"):
                                caption_text += str(resolved.text).strip() + " "
                        except Exception:
                            pass
            # Fallback: try a direct text attribute
            if not caption_text:
                fallback = getattr(pic, "text", None) or getattr(pic, "caption", None)
                if fallback:
                    caption_text = str(fallback).strip()

            caption_text = caption_text.strip()
            if caption_text:
                sections.append({
                    "text": caption_text,
                    "section_path": _build_section_path(current_headings),
                    "chunk_type": "figure_caption",
                })

    # Extract metadata hints
    metadata: dict = {}
    md_text = doc.export_to_markdown()
    # DOI extraction heuristic
    doi_match = re.search(r"10\.\d{4,}/[^\s]+", md_text)
    if doi_match:
        doi = doi_match.group(0).rstrip(".,;:)]\">}'")
        # Strip concatenated words from PDF line-break artifacts (e.g. ".-The")
        doi = re.sub(r"(?<=[^A-Za-z])[.\-][A-Z][a-zA-Z]*$", "", doi)
        doi = doi.rstrip(".-")
        metadata["doi"] = doi

    return ParsedDocument(title=title or "Untitled", sections=sections, metadata=metadata)


def _parse_worker(pdf_path_str: str, pipeline_options: PdfPipelineOptions, queue: multiprocessing.Queue) -> None:
    """Full PDF parse in a child process.

    Converts the PDF and extracts all structured content, then puts a
    picklable ParsedDocument on the queue.  Runs in a separate process
    so the parent can kill it on timeout, reclaiming all memory.
    """
    converter = None
    try:
        converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
            }
        )
        result = converter.convert(pdf_path_str, raises_on_error=False)
        parsed = _extract_document_content(result, Path(pdf_path_str))
        queue.put(("ok", parsed))
    except MemoryError:
        queue.put(("memory_error", None))
    except Exception as e:
        queue.put(("error", str(e)))
    finally:
        del converter
        gc.collect()


def _run_parse_subprocess(
    pdf_path: Path, pipeline_options: PdfPipelineOptions, timeout: int,
) -> ParsedDocument | None:
    """Run the parse worker in a subprocess with a timeout.

    Returns a ParsedDocument on success or failure, or None if the process
    timed out (caller should retry with different options).

    NOTE: We read from the queue *before* joining the process.  The pickled
    ParsedDocument can exceed the OS pipe buffer (64 KB on Linux).  If the
    parent calls proc.join() first, the child blocks on queue.put() waiting
    for the pipe to drain — classic multiprocessing deadlock.
    """
    import queue as _queue_mod

    queue: multiprocessing.Queue = multiprocessing.Queue()
    proc = multiprocessing.Process(
        target=_parse_worker,
        args=(str(pdf_path), pipeline_options, queue),
        daemon=True,
    )
    proc.start()

    # Read result from queue BEFORE joining — avoids pipe-buffer deadlock.
    try:
        status, payload = queue.get(timeout=timeout)
    except _queue_mod.Empty:
        # Timeout — no result produced
        if proc.is_alive():
            logger.error("PDF parsing timed out after %ds: %s", timeout, pdf_path.name)
            proc.kill()
        proc.join(timeout=5)
        return None  # signal caller to retry

    # Result received — wait briefly for process cleanup
    proc.join(timeout=10)
    if proc.is_alive():
        proc.kill()
        proc.join(timeout=5)

    if status == "memory_error":
        logger.error("PDF parsing ran out of memory: %s", pdf_path.name)
        return ParsedDocument(title="Untitled", error="Out of memory during parsing")
    if status == "error":
        logger.error("PDF parsing failed for %s: %s", pdf_path.name, payload)
        return ParsedDocument(title="Untitled", error=payload)

    return payload


def parse_pdf(pdf_path: Path, timeout: int | None = None) -> ParsedDocument:
    """Parse a PDF using Docling, extracting structured sections, tables, and figures.

    Runs the conversion in a child process so it can be killed on timeout.
    If table structure detection times out, retries without it.
    """
    if timeout is None:
        import backend.config
        timeout = backend.config.settings.parse_timeout

    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_table_structure = True
    pipeline_options.table_structure_options = TableStructureOptions(
        do_cell_matching=True,
        mode=TableFormerMode.FAST,
    )
    pipeline_options.do_ocr = False  # publisher PDFs have selectable text
    pipeline_options.accelerator_options = AcceleratorOptions(
        device=AcceleratorDevice.CPU,
    )

    table_timeout = min(timeout, 60)
    result = _run_parse_subprocess(pdf_path, pipeline_options, table_timeout)
    if result is not None:
        return result

    # Table structure timed out — retry without it
    logger.warning("Retrying %s without table structure detection", pdf_path.name)
    pipeline_options.do_table_structure = False
    result = _run_parse_subprocess(pdf_path, pipeline_options, table_timeout)
    if result is not None:
        return result

    return ParsedDocument(title="Untitled", error=f"Parsing timed out after {table_timeout}s (both attempts)")
