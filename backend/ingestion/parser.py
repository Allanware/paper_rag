from __future__ import annotations

import gc
import logging
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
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


def _build_section_path(headings: list[str]) -> str:
    """Build a section path from heading hierarchy: 'Methods > Cell Culture'."""
    return " > ".join(headings) if headings else "Body"


def parse_pdf(pdf_path: Path, timeout: int | None = None) -> ParsedDocument:
    """Parse a PDF using Docling, extracting structured sections, tables, and figures."""
    if timeout is None:
        import backend.config
        timeout = backend.config.settings.parse_timeout

    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_table_structure = True
    pipeline_options.table_structure_options = TableStructureOptions(
        do_cell_matching=True,
        mode=TableFormerMode.ACCURATE,
    )
    pipeline_options.accelerator_options = AcceleratorOptions(
        device=AcceleratorDevice.CPU,
    )

    converter = None
    executor = None
    try:
        converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
            }
        )

        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(converter.convert, str(pdf_path), raises_on_error=False)
        result = future.result(timeout=timeout)
    except FuturesTimeoutError:
        logger.error("PDF parsing timed out after %ds: %s", timeout, pdf_path.name)
        future.cancel()
        return ParsedDocument(title="Untitled", error=f"Parsing timed out after {timeout}s")
    except MemoryError:
        logger.error("PDF parsing ran out of memory: %s", pdf_path.name)
        return ParsedDocument(title="Untitled", error="Out of memory during parsing")
    except Exception as e:
        logger.error("PDF parsing failed for %s: %s", pdf_path.name, e)
        return ParsedDocument(title="Untitled", error=str(e))
    finally:
        if executor is not None:
            executor.shutdown(wait=False)
        del converter
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    doc = result.document

    # Extract title: Docling uses 'name' on DoclingDocument
    title = ""
    if hasattr(doc, "name") and doc.name:
        title = doc.name if isinstance(doc.name, str) else str(doc.name)

    sections: list[dict] = []
    current_headings: list[str] = []

    for item, level in doc.iterate_items():
        if isinstance(item, SectionHeaderItem):
            # Adjust heading stack to current level
            while len(current_headings) >= level:
                current_headings.pop()
            current_headings.append(item.text)
        elif isinstance(item, TextItem):
            # Check if it's a heading by examining the item label (fallback)
            label = getattr(item, "label", "")
            if label and "heading" in str(label).lower():
                while len(current_headings) >= level:
                    current_headings.pop()
                current_headings.append(item.text)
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
                logger.warning("Failed to export table, skipping.")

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
