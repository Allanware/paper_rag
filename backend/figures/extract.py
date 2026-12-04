"""Extract figures and tables (image + caption + context) from a PDF with Docling.

Caption rules, in order (decided from a pilot over core PDFs):
1. Docling's own caption link, counted only when it is on a figure big enough to keep
   (PLOS ONE PDFs link each caption to a tiny "Fig" icon next to the real figure) and when
   it starts with a label. A linked caption without one (a running header, body text, or a
   legend whose "Figure N." line is a separate paragraph) is used only if rules 3-4 find nothing.
2. A "Fig. N" caption printed inside the figure's own box in the PDF text layer
   (Nature-style crops include their caption).
3. The nearest unused "Figure N / Table N" text on the same page. NIH author
   manuscripts print "Figure 1." as a heading with the legend as the next paragraph.
4. The first such label on the next page, if no other figure has that label yet.
   Full-page figures carry their caption over. Sharing labels was tried: across the
   core library most "shared" items were different figures whose own caption sat
   inside the image crop, so a label is never reused.
5. Otherwise the item is dropped and reported.

A chosen caption then takes its legend when that is printed as separate paragraphs: the paragraph
after a bare "Figure 1." label, "(A) ..." panel paragraphs after a title, and the rest of a caption
that a page break cut mid-sentence.

Citing text is whole paragraphs: Docling splits a paragraph at a page or column break, a figure or
an equation, and `paragraphs` joins the parts back together.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

MIN_PAGE_AREA = 0.03  # smaller detections are journal/agency logos and icons
SHORT_CAPTION = 25    # a caption this short is a bare label; append the next paragraph
MAX_CITING = 5        # shortcut: keep the first 5 citing paragraphs, raise if search misses context
MAX_CITING_CHARS = 1500

# A label: "Figure 3", "Fig. S2", "Supplementary Table 1", "Extended Data Fig. 5"
LABEL_RE = re.compile(r"^\s*(?i:(supplementa\w*|extended\s+data)\s+)?(?i:(fig(?:ure)?s?\.?|tables?))\s*(S?\d+)")
# A caption starts with a label followed by punctuation, end of text, or a capital/paren,
# which rules out body text such as "Figure 1 shows ..." or "Fig. 2(b), and ...".
CAPTION_RE = re.compile(LABEL_RE.pattern + r"(?=\s*$|\s*[.:|–—-]|\s+[A-Z(])")
# A legend paragraph for one or more panels: "(A) Diagram ...", "(a-c) ...", "(A and B) ...", "A) timeline"
PANEL_RE = re.compile(r"^\(?[A-Za-z](?:\s?(?:[-–,&]|and)\s?[A-Za-z])*\)\s")
# BMC journals print the title, then "Figure 2", then the title again with the legend
REPEATED_TITLE_RE = re.compile(r"^(.{10,}?)\s+((?:Figure|Table)\s+\d+)\s+\1")
PLACEHOLDER_RE = re.compile(r"see next page for caption", re.I)  # under a full-page Nature figure
# eLife prints this inside a caption that runs over the page
CONTINUED_RE = re.compile(r"\s*\bFigure \d+ continued on next page\s*")
# A supplementary item labelled only "S3: ..."
BARE_S_RE = re.compile(r"^\s*()()(S\d+)\s*[:.|]")


@dataclass
class Item:
    """One document item in reading order."""
    kind: str                 # "figure", "table", "header", "formula", "footnote", "text"
    page: int
    text: str = ""
    caption: str = ""         # Docling-linked caption (figures/tables)
    caption_pos: int | None = None  # index of the linked caption item
    linked: bool = False      # text item that is some figure's Docling caption
    area: float = 0.0         # fraction of the page (figures/tables)
    inner_caption: str = ""   # caption found in the PDF text inside the figure's box
    ref: object = field(default=None, repr=False)


SENTENCE_END = re.compile(r"[.!?][\"'”’)\]\d,–\-\s]*$")  # "cells.", "(Fig. 2).", "reported.12", "methods. 130 -134"


def _furniture(items: list[Item]) -> set[int]:
    """Text items printed more than once, page number aside: running headers and footers Docling kept as text."""
    def line(it: Item) -> str:
        return re.sub(r"\d+", "#", it.text.strip())
    texts = {j: it for j, it in enumerate(items) if it.kind == "text" and not CAPTION_RE.match(it.text)}  # not "Figure 2."
    seen = Counter(line(it) for it in texts.values())
    return {j for j, it in texts.items() if seen[line(it)] > 1}


def _cut(caption: str) -> bool:
    """Whether a caption stops mid-sentence after at least one full sentence: it ran onto the next page.
    A caption that is only a title often has no full stop at all."""
    body = LABEL_RE.sub("", caption, count=1).lstrip(" .:|")
    return not SENTENCE_END.search(caption) and bool(re.search(r"[.!?]\)?\s", body))


def parse_label(caption: str, kind: str) -> tuple[str, str]:
    """Return (label, kind) from a chosen caption, e.g. ("Supplementary Figure 2", "figure")."""
    m = LABEL_RE.match(caption) or BARE_S_RE.match(caption)  # not CAPTION_RE: some PDFs print "Figure 1). ..."
    if not m:
        return ("Table" if kind == "table" else "Figure"), kind
    prefix, word, num = m.groups()
    if word:
        kind = "table" if word.lower().startswith("tab") else "figure"
    kind = kind or "figure"
    prefix = "" if not prefix else "Extended Data " if prefix.lower().startswith("ext") else "Supplementary "
    return f"{prefix}{kind.title()} {num}", kind


def assign_captions(items: list[Item]) -> tuple[dict[int, tuple[str, str]], list[int]]:
    """Map figure/table index -> (caption, how). Also returns indices of dropped items."""
    figs = [k for k, it in enumerate(items) if it.kind in ("figure", "table") and it.area >= MIN_PAGE_AREA]
    labels = [j for j, it in enumerate(items) if it.kind in ("header", "text") and CAPTION_RE.match(it.text)
              and not PLACEHOLDER_RE.search(it.text)]
    used: set[int] = set()
    out: dict[int, tuple[str, str]] = {}
    skip = _furniture(items)
    tails = _flow(items)[1]

    def with_legend(j: int, cap: str = "") -> str:
        """The caption at item j plus its legend: the paragraph after a bare "Figure 1." label, any
        "(A) ..." panel paragraphs printed after the title, and the rest of a caption cut by a page break."""
        cap = cap or items[j].text.strip()
        for k in range(j + 1, len(items)):
            nxt, text = items[k], items[k].text.strip()
            if nxt.kind in ("figure", "table") or k in skip or text in cap:  # `in cap`: Docling linked it already
                continue
            # a bare "Table 1" (manuscripts print the title as a heading under it) or "Figure 2). Lifetime imaging:"
            bare = len(cap) < SHORT_CAPTION or cap.endswith(":")
            if k in tails and items[tails[k]].text.strip() in cap:
                pass
            elif (nxt.page != items[j].page or nxt.kind not in (("text", "header") if bare else ("text",))
                    or CAPTION_RE.match(text) or not (bare or PANEL_RE.match(text))):
                break
            cap = f"{cap} {text}"
        return CONTINUED_RE.sub(" ", cap).strip()

    held: dict[int, str] = {}  # Docling captions without a label, used if rules 3-4 find nothing
    for k in figs:
        it = items[k]
        if it.caption and not PLACEHOLDER_RE.search(it.caption):  # rule 4 finds the real one
            caption = it.caption
            if m := REPEATED_TITLE_RE.match(caption):
                caption = caption[m.start(2):]
            if it.caption_pos is not None:
                caption = with_legend(it.caption_pos, caption)
            if LABEL_RE.match(caption):
                out[k] = (caption, "docling")
            else:
                held[k] = caption
        elif it.inner_caption:
            out[k] = (it.inner_caption, "in_figure")

    # held items go last, so a piece of a figure Docling split up can't take its sibling's label
    for k in sorted(figs, key=lambda k: k in held):
        if k in out:
            continue
        same = [j for j in labels if j not in used and not items[j].linked and items[j].page == items[k].page]
        if same:
            # prefer a label of the same kind, then the nearest in reading order
            j = min(same, key=lambda j: (parse_label(items[j].text, "")[1] != items[k].kind, abs(j - k)))
            used.add(j)
            out[k] = (with_legend(j), "same_page")

    claimed = {parse_label(cap, "")[0] for cap, _ in out.values()}
    for k in figs:
        if k in out:
            continue
        nxt = [j for j in labels if items[j].page == items[k].page + 1]
        if nxt and (label := parse_label(items[nxt[0]].text, "")[0]) not in claimed:
            claimed.add(label)
            out[k] = (with_legend(nxt[0]), "next_page")

    for k, caption in held.items():
        out.setdefault(k, (caption, "docling"))
    return out, [k for k in figs if k not in out]


def mention_end(text: str, label: str) -> int | None:
    """End offset of the first mention of the label in text, e.g. "Fig. 3b" or "Figs. 2 and 3" for Figure 3."""
    m = re.match(r"(Supplementary |Extended Data )?(Figure|Table) (S?\d+)", label)
    if not m:
        return None
    prefix, word, num = m.groups()
    kind = r"fig(?:ure)?s?\.?" if word == "Figure" else r"tables?"
    # only a list or range of other numbers may come between ("Figs. 2(e-f), 3c, and 4", "Figs. 3 to 5"),
    # so "Fig. 4b, t = 1 min" is not Figure 1
    others = r"(?:S?\d+\s?(?:[a-z](?:\s*[-–]\s*[a-z])?)*(?:\([a-z\s,–-]*\))?\s*(?:(?:,|and|&|to|[-–])\s*)+)*"
    pat = rf"\b(?:(supplementa\w*|supporting|suppl\.|extended\s+data)\s+)?{kind}\s*{others}{re.escape(num)}[a-z]?\b"
    for hit in re.finditer(pat, text, re.I):
        # "Supplementary Fig. 4" and "Extended Data Fig. 4" are not Figure 4, and vice versa
        found = hit.group(1) and ("Extended Data " if hit.group(1).lower().startswith("ext") else "Supplementary ")
        if (found or None) == prefix:
            return hit.end()
    return None


PLOS_FIGURE_DOI = re.compile(r"\s*\bdoi:10\.1371/journal\.[a-z]+\.\d+\.[gt]\d+\b\s*")  # printed under each PLOS figure
# An ending that can only be a cut: "...decreases glycolysis in", "...Conversely,", "hyperspec-"
CUT_END = re.compile(
    r"(?:[,;]|[a-z]-|\b(?:a|an|the|of|in|on|at|to|for|by|with|from|into|and|or|but|than|that|which|as|is|are|was|were|be"
    r"|been|this|these|those|their|its|our|between|both|not|we|can|may|will|has|have|had|after|before|during|while"
    r"|when|whereas|if|using|via|per))$")


def _certain_cut(text: str) -> bool:
    return bool(CUT_END.search(text)) or text.count("(") > text.count(")")


MIN_OPEN = 60    # a shorter unfinished item is an axis label or a heading, not the start of a split paragraph
MIN_BODY = 100   # a finished paragraph this long ends the wait for a continuation


def _continues(text: str) -> bool:
    """Whether a part reads as the middle of a sentence: lowercase, or a bracket ("( p < 0.05), while ...")."""
    return text[:1].islower() or (text[:1] == "(" and not PANEL_RE.match(text))


def paragraphs(items: list[Item]) -> dict[int, str]:
    """Body paragraphs by the index of their first part.

    Docling splits a paragraph at a page or column break, a figure or a display equation. A part is
    joined back onto the last paragraph left mid-sentence if it reads as a continuation, or if that
    paragraph was certainly cut ("... decreases glycolysis in") and the part after it is no better fit.
    Page numbers, running footers, footnotes, a figure with its caption and legend, and equations may
    sit in between ("[equation]" marks one); another full paragraph, or more than two pages, may not.
    """
    return _flow(items)[0]


def _flow(items: list[Item]) -> tuple[dict[int, str], dict[int, int]]:
    """(paragraphs, caption tails). A tail maps a text item to the caption it finishes: a caption cut
    mid-sentence takes the next lowercase part, unless a body paragraph has the better claim to it."""
    skip = _furniture(items)
    # index, text, right after an equation, right after a figure/caption, the cut caption right before it
    body: list[tuple[int, str, bool, bool, int | None]] = []
    equation = floated = False
    cut_caption: int | None = None
    for j, it in enumerate(items):
        text = PLOS_FIGURE_DOI.sub(" ", it.text).strip()
        if it.kind == "formula":
            equation = True
        elif it.kind in ("figure", "table"):
            floated = True
        elif it.kind != "text" or j in skip or not text:
            pass
        elif it.linked or CAPTION_RE.match(text):
            cut_caption, floated = (j if _cut(text) else None), True
        else:
            body.append((j, text, equation, floated, cut_caption if text[0].islower() else None))
            equation, floated, cut_caption = False, False, None

    out: dict[int, str] = {}
    tails: dict[int, int] = {}
    waiting: int | None = None  # the paragraph left mid-sentence
    page = 0
    for n, (j, text, equation, floated, caption) in enumerate(body):
        if waiting is not None and items[j].page > page + 2:
            waiting = None
        head = out.get(waiting, "")
        if caption is not None and (waiting is None or (_certain_cut(items[caption].text.strip()) and not _certain_cut(head))):
            tails[j] = caption
            continue
        if waiting is not None and equation and not _continues(text):
            out[waiting], waiting = f"{head} [equation]", None  # "... is given by" + equation; a new sentence follows
        key = j
        if waiting is not None and _continues(text):
            key = waiting
        elif waiting is not None and _certain_cut(head):
            if n + 1 < len(body) and _continues(body[n + 1][1]):
                out[j] = text  # a footer or the other column got in between; the next part is the continuation
                continue
            key = waiting
        if key == j:
            out[j] = text
        elif re.search(r"[a-z]-$", head):  # "mitochon-" + "drial": drop the hyphen, as the parser does at line ends
            out[key] = head[:-1] + text
        else:
            out[key] = f"{head} [equation] {text}" if equation else f"{head} {text}"
        if not SENTENCE_END.search(out[key]) and len(out[key]) >= MIN_OPEN:
            waiting, page = key, items[j].page
        elif key == waiting or (len(text) >= MIN_BODY and not PANEL_RE.match(text) and not floated):
            waiting = None
    return out, tails


def find_citing(items: list[Item], label: str) -> list[int]:
    """Indices of body paragraphs that mention the label (see `paragraphs` for the text)."""
    return [j for j, text in paragraphs(items).items() if mention_end(text, label) is not None][:MAX_CITING]


def excerpt(text: str, end: int, limit: int = MAX_CITING_CHARS) -> str:
    """At most `limit` chars of a paragraph that include its mention ending at `end`; cuts are marked "…"."""
    if len(text) <= limit:
        return text
    if end <= limit:
        return text[:limit].rsplit(" ", 1)[0] + " …"
    # the mention is late in a long paragraph: end with its sentence and start at a sentence start
    stop = text.find(". ", end)
    stop = len(text) if stop == -1 else stop + 1
    start = stop - limit
    sentence = text.find(". ", start)
    start = sentence + 2 if sentence != -1 and sentence + 2 < end else start
    return "… " + text[start:stop].strip() + (" …" if stop < len(text) else "")


def section_of(items: list[Item], k: int) -> str:
    for it in reversed(items[:k]):
        if it.kind == "header" and not CAPTION_RE.match(it.text) and "author manuscript" not in it.text.lower():
            return it.text.strip()
    return ""


def make_converter():
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        AcceleratorDevice, AcceleratorOptions, PdfPipelineOptions, TableFormerMode, TableStructureOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption

    opts = PdfPipelineOptions()
    opts.do_ocr = False  # publisher PDFs have selectable text
    opts.do_table_structure = True
    opts.table_structure_options = TableStructureOptions(do_cell_matching=True, mode=TableFormerMode.FAST)
    opts.accelerator_options = AcceleratorOptions(device=AcceleratorDevice.CPU)
    opts.generate_picture_images = True
    opts.generate_table_images = True
    opts.images_scale = 2.0  # ~144 DPI: axis labels stay readable
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})


def caption_in_text(text: str) -> str:
    """The caption inside a figure's text layer: from the first "Fig. N" line to the end."""
    lines = [line.strip() for line in text.splitlines()]
    start = next((i for i, line in enumerate(lines) if CAPTION_RE.match(line)), None)
    if start is None:
        return ""
    return " ".join(" ".join(lines[start:]).split())[:MAX_CITING_CHARS]


def _items(doc, pdf) -> list[Item]:
    """Docling items in reading order; `pdf` is the same file opened with pypdfium2."""
    from docling_core.types.doc import PictureItem, SectionHeaderItem, TableItem, TextItem

    items: list[Item] = []
    pos: dict[str, int] = {}
    for it, _level in doc.iterate_items():
        if not getattr(it, "prov", None):
            continue
        prov = it.prov[0]
        if isinstance(it, (PictureItem, TableItem)):
            size, b = doc.pages[prov.page_no].size, prov.bbox
            area = abs((b.r - b.l) * (b.t - b.b)) / (size.width * size.height)
            kind = "table" if isinstance(it, TableItem) else "figure"
            item = Item(kind, prov.page_no, caption=it.caption_text(doc).strip(), area=area, ref=it)
            if not item.caption and area >= MIN_PAGE_AREA:
                box = b.to_bottom_left_origin(size.height)
                text = pdf[prov.page_no - 1].get_textpage().get_text_bounded(
                    left=box.l, bottom=box.b, right=box.r, top=box.t)
                item.inner_caption = caption_in_text(text)
            items.append(item)
        elif isinstance(it, TextItem):
            # a display equation has no text without Docling's formula model; it only marks a gap in a paragraph
            kind = "header" if isinstance(it, SectionHeaderItem) else it.label.value if it.label in ("formula", "footnote") else "text"
            pos[it.self_ref] = len(items)
            items.append(Item(kind, prov.page_no, it.text))
    for item in items:
        if item.ref is None or not item.ref.captions:
            continue
        if item.area < MIN_PAGE_AREA:
            item.caption = ""  # a dropped icon's caption stays free for the real figure
            continue
        item.caption_pos = pos.get(item.ref.captions[0].cref)
        for c in item.ref.captions:
            if c.cref in pos:
                items[pos[c.cref]].linked = True
    return items


def extract_figures(converter, pdf_path: Path) -> tuple[list[dict], list[str]]:
    """Return (figures, dropped). Each figure dict has the FigureMeta content fields plus a PIL `image`."""
    import pypdfium2 as pdfium

    from backend.ingestion.parser import decode_doc_glyphs

    doc = converter.convert(str(pdf_path)).document
    decode_doc_glyphs(doc, pdf_path)
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        items = _items(doc, pdf)
    finally:
        pdf.close()
    captions, dropped_idx = assign_captions(items)
    paras = paragraphs(items)
    figures, dropped = [], [f"p{items[k].page} {items[k].kind} (no caption)" for k in dropped_idx]
    for k, (caption, how) in sorted(captions.items()):
        image = items[k].ref.get_image(doc)
        if image is None:
            dropped.append(f"p{items[k].page} {items[k].kind} (no image)")
            continue
        label, kind = parse_label(caption, items[k].kind)
        cites = find_citing(items, label)
        figures.append(dict(
            kind=kind, label=label, caption=caption,
            citing="\n\n".join(excerpt(paras[j], mention_end(paras[j], label)) for j in cites),
            # where the text discusses it; manuscripts park figures after the references
            section=section_of(items, cites[0] if cites else k),
            page=items[k].page, how=how, image=image,
        ))
    return figures, dropped
