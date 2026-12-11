"""Extract figures and tables (image + caption + context) from a PDF with Docling.

Caption rules, in order (decided from a pilot over core PDFs):
1. Docling's own caption link, counted only when it is on a figure big enough to keep
   (PLOS ONE PDFs link each caption to a tiny "Fig" icon next to the real figure) and when
   it starts with a label. A linked caption without one (a running header, body text, or a
   legend whose "Figure N." line is a separate paragraph) is used only if rules 3-4 find nothing.
2. A "Fig. N" caption printed inside the figure's own box in the PDF text layer
   (Nature-style crops include their caption). It beats a Docling link to a different label:
   Docling then linked the next figure's caption, which goes back to rule 3.
3. The nearest unused "Figure N / Table N" text on the same page. NIH author
   manuscripts print "Figure 1." as a heading with the legend as the next paragraph.
4. The first such label on the next page, if no other figure has that label yet.
   Full-page figures carry their caption over. Sharing labels was tried: across the
   core library most "shared" items were different figures whose own caption sat
   inside the image crop, so a label is never reused.
5. A label still unclaimed takes the pieces under the size limit of its kind on its page, as one
   figure: Docling cuts a multi-panel figure into its panels, and some tables are small.
6. A label still unclaimed with no such pieces (Docling saw no figure or table) takes its page: for a
   table, from the label to the end of the page, which is the table printed as plain text.
7. Pictures still without a caption join the one captioned figure on their page as its panels, when
   together they fill most of the box around them (Docling cut the figure up and linked one panel).
8. A figure without a caption is dropped and reported.

A chosen caption then takes its legend when that is printed as separate paragraphs: the paragraph
after a bare "Figure 1." label, "(A) ..." or "a , ..." panel paragraphs after a title, the rest of a
caption that a page or column break cut mid-sentence, and the text under the same label on the next
page when the caption ends "(Continued)".

Citing text is whole paragraphs: Docling splits a paragraph at a page or column break, a figure or
an equation, and `paragraphs` joins the parts back together. Where Docling gives the position of a
text on its page, that decides what the reading order leaves open: text inside a figure's box is part
of the figure, a caption's second column is the block beside or right under it, and a paragraph cut
at the foot of a column goes on with the unclaimed lowercase text that opens the next column or page.
A quote whose start or end was still lost is marked "…".
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

MIN_PAGE_AREA = 0.03  # smaller detections are journal/agency logos and icons
SHORT_CAPTION = 25    # a caption this short is a bare label; append the next paragraph
PANEL_MIN_AREA = 0.01  # a leftover picture this big can be a panel of the figure beside it; PLOS "Fig" icons are 0.006
PANEL_FILL = 0.5       # the panels of one figure cover at least this much of the box around them
PANEL_MARGIN = 0.02    # page fraction kept around a figure cropped as the box around its panels
MAX_CITING = 5        # shortcut: keep the first 5 citing paragraphs, raise if search misses context
MAX_CITING_CHARS = 1500

# A label: "Figure 3", "Fig. S2", "Supplementary Table 1", "Extended Data Fig. 5"
LABEL_RE = re.compile(r"^\s*(?i:(supplementa\w*|extended\s+data)\s+)?(?i:(fig(?:ure)?s?\.?|tables?))\s*(S?\d+)")
# A caption starts with a label followed by punctuation, end of text, or a capital/paren,
# which rules out body text such as "Figure 1 shows ..." or "Fig. 2(b), and ...".
CAPTION_RE = re.compile(LABEL_RE.pattern + r"(?=\s*$|\s*[.:|–—-]|\s+[A-Z(])")
# A legend paragraph for one or more panels: "(A) Diagram ...", "(a-c) ...", "(A and B) ...", "A) timeline", "( A-B ) UMAP"
# The start of a panel legend: "(A) ...", "a-c) ...", "( A-B ) ...", and Nature's bold letter "a , ..." / "e -g , ..."
PANEL_RE = re.compile(r"^(?:\(\s?)?[A-Za-z](?:\s?(?:[-–,&]|and)\s?[A-Za-z])*\s?\)\s|^[a-z](?:\s?[-–,]\s?[a-z])*\s,\s")
# BMC journals print the title, then "Figure 2", then the title again with the legend
REPEATED_TITLE_RE = re.compile(r"^(.{10,}?)\s+((?:Figure|Table)\s+\d+)\s+\1")
PLACEHOLDER_RE = re.compile(r"see next page for caption", re.I)  # under a full-page Nature figure
# eLife prints this inside a caption that runs over the page
CONTINUED_RE = re.compile(r"\s*\bFigure \d+ continued on next page\s*")
# BMC journals also print the title and the label as a heading over the legend: "CellProfiler overview Figure 1"
TRAILING_LABEL_RE = re.compile(r"^.{10,}?\s((?:Figure|Table)\s+\d+)\s*$")
# Margin text that Docling fuses into paragraphs and captions: the bioRxiv notice (read in pieces) and a proof stamp
WATERMARK_RE = re.compile(
    r"\s*(?:bioRxiv\s+preprint\s+doi:\s*\S+\s+this\s+version\s+posted\s+\w+\s+\d+,\s+\d{4}\.\s+The\s+copyright\s+holder\s+for\s+this\s+preprint"
    r"|\(which\s+was\s+not\s+certified\s+by\s+peer\s+review\)\s+is\s+the\s+author/funder,\s+who\s+has\s+granted\s+bioRxiv\s+a\s+license"
    r"\s+to\s+display\s+the\s+preprint\s+in\s+perpetuity\.\s+It\s+is\s+made"
    r"|available\s+under\s+a\s?CC-BY(?:-[A-Z]+)*\s+4\.0\s+International\s+license\s?\."
    r"|ARTICLE IN PRESS)\s*")
FURNITURE_HEADING_RE = re.compile(r"author manuscript", re.I)  # the margin text of NIH manuscripts, read as a heading
SCHEME_RE = re.compile(r"^\s*Scheme\s+([IVX]+|\d+)\b")
# "FIGURE 3 (Continued)" over the rest of a legend on the next page, and the end of the caption it continues
CONTINUED_LABEL_RE = re.compile(r"\s*\(\s*continued\s*\)\s*$", re.I)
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
    box: tuple[float, float, float, float] = (0, 0, 1, 1)  # left, top, right, bottom as fractions of the page
    inner_caption: str = ""   # caption found in the PDF text inside the figure's box
    parts: tuple[int, ...] = ()  # set by assign_captions: the items whose boxes make up this figure (rules 5-6)
    ref: object = field(default=None, repr=False)


# "cells.", "(Fig. 2).", "reported.12", "methods. 130 -134", and a reference in an NIH manuscript: "... 104:258-67. [PubMed: 23332078]"
SENTENCE_END = re.compile(r"[.!?][\"'”’)\]\d,–\-\s]*(?:\[PubMed: \d+\]\s*)?$")


def _label_text(it: Item) -> str:
    """The item's text as the start of a caption; a title line that ends in the label gives the bare label."""
    text = it.text.strip()
    if len(bare := CONTINUED_LABEL_RE.sub("", text)) < SHORT_CAPTION:
        text = bare
    title = it.kind == "header" or (len(text) < 120 and ". " not in text)  # not a sentence that ends "... in Figure 4"
    m = TRAILING_LABEL_RE.match(text) if title else None
    return m.group(1) if m else text


def _bare_label(it: Item) -> bool:
    """A label alone ("Figure 3.", "FIGURE 3 (Continued)"): its legend is the next paragraph."""
    text = _label_text(it)
    m = LABEL_RE.match(text)
    return bool(m) and not text[m.end():].strip(" .:|")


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
        scheme = SCHEME_RE.match(caption)
        return (f"Scheme {scheme[1]}" if scheme else "Table" if kind == "table" else "Figure"), kind
    prefix, word, num = m.groups()
    if word:
        kind = "table" if word.lower().startswith("tab") else "figure"
    kind = kind or "figure"
    prefix = "" if not prefix else "Extended Data " if prefix.lower().startswith("ext") else "Supplementary "
    return f"{prefix}{kind.title()} {num}", kind


def assign_captions(items: list[Item]) -> tuple[dict[int, tuple[str, str]], list[int]]:
    """Map figure/table index -> (caption, how). Also returns indices of dropped items."""
    figs = [k for k, it in enumerate(items) if it.kind in ("figure", "table") and it.area >= MIN_PAGE_AREA]
    labels = [j for j, it in enumerate(items) if it.kind in ("header", "text") and CAPTION_RE.match(_label_text(it))
              and not PLACEHOLDER_RE.search(it.text)]
    used: set[int] = set()
    freed: set[int] = set()  # captions Docling linked to the wrong figure
    out: dict[int, tuple[str, str]] = {}
    skip = _furniture(items)
    tails = _flow(items)[1]

    def with_legend(j: int, cap: str = "") -> str:
        """The caption at item j plus its legend: the paragraph after a bare "Figure 1." label, any
        "(A) ..." panel paragraphs printed after the title, and the rest of a caption cut by a page break."""
        cap = cap or _label_text(items[j])
        for k in range(j + 1, len(items)):
            nxt, text = items[k], items[k].text.strip()
            if nxt.kind in ("figure", "table") or k in skip or text in cap:  # `in cap`: Docling linked it already
                continue
            # a bare "Table 1" (manuscripts print the title as a heading under it) or "Figure 2). Lifetime imaging:"
            bare = len(cap) < SHORT_CAPTION or cap.endswith(":")
            if k in tails and items[tails[k]].text.strip() in cap:
                pass
            elif (nxt.page != items[j].page or nxt.kind not in (("text", "header") if bare else ("text",))
                    or CAPTION_RE.match(text) or not (bare or PANEL_RE.match(text) or (
                        # the title's second line, read as its own item: "... Allow In Vitro" | "Drug Screening" | "(A) ..."
                        not SENTENCE_END.search(cap) and len(text) < 80 and k + 1 < len(items)
                        and PANEL_RE.match(items[k + 1].text.strip())))):
                break
            cap = f"{cap} {text}"
        for k in sorted(tails):  # a second column that the parser read further on
            if tails[k] == j and items[k].text.strip() not in cap:
                cap = f"{cap} {items[k].text.strip()}"
        if len(cap) < SHORT_CAPTION:
            # still a bare label: Docling can read the heading that titles a table before the "Table 3" over it
            before = next((i for i in range(j - 1, -1, -1) if items[i].kind not in ("figure", "table") and i not in skip), None)
            if before is not None and items[before].kind == "header" and items[before].page == items[j].page \
                    and not CAPTION_RE.match(_label_text(items[before])) and not FURNITURE_HEADING_RE.search(items[before].text):
                cap = f"{cap} {items[before].text.strip()}"
        return CONTINUED_RE.sub(" ", cap).strip()

    held: dict[int, str] = {}  # Docling captions without a label, used if rules 3-4 find nothing
    for k in figs:
        it = items[k]
        inner, bare = it.inner_caption, CONTINUED_LABEL_RE.sub("", it.inner_caption)
        if PLACEHOLDER_RE.search(inner) or (bare != inner and len(bare) < SHORT_CAPTION):  # "FIGURE 3 (Continued)": legend overleaf
            inner = ""
        if it.caption and not PLACEHOLDER_RE.search(it.caption):  # rule 4 finds the real one
            caption = it.caption
            if inner and parse_label(inner, "")[0] != parse_label(caption, "")[0]:
                out[k] = (inner, "in_figure")
                freed.add(it.caption_pos)
                continue
            if m := REPEATED_TITLE_RE.match(caption):
                caption = caption[m.start(2):]
            if it.caption_pos is not None:
                caption = with_legend(it.caption_pos, caption)
            if LABEL_RE.match(caption) or SCHEME_RE.match(caption):
                out[k] = (caption, "docling")
            else:
                held[k] = caption
        elif inner:
            out[k] = (inner, "in_figure")

    # held items go last, so a piece of a figure Docling split up can't take its sibling's label
    for k in sorted(figs, key=lambda k: k in held):
        if k in out:
            continue
        same = [j for j in labels if j not in used and (not items[j].linked or j in freed) and items[j].page == items[k].page]
        if same:
            # prefer a label of the same kind, then the nearest in reading order
            j = min(same, key=lambda j: (parse_label(_label_text(items[j]), "")[1] != items[k].kind, abs(j - k)))
            used.add(j)
            out[k] = (with_legend(j), "same_page")

    claimed = {parse_label(cap, "")[0] for cap, _ in out.values()}
    for k in figs:
        if k in out:
            continue
        nxt = [j for j in labels if items[j].page == items[k].page + 1]
        if nxt and (label := parse_label(_label_text(items[nxt[0]]), "")[0]) not in claimed:
            claimed.add(label)
            out[k] = (with_legend(nxt[0]), "next_page")

    # rules 5 and 6: labels no figure has. A label printed twice (a legend list, then the figure's own page)
    # is the figure's at its last printing.
    small = [k for k, it in enumerate(items) if it.kind in ("figure", "table") and it.area < MIN_PAGE_AREA]
    free = {j: parse_label(_label_text(items[j]), "") for j in labels
            if j not in used and (not items[j].linked or j in freed)}
    for rule in ("pieces", "page"):
        for j, (label, kind) in reversed(free.items()):
            if label in claimed:
                continue
            if rule == "page":
                out[j] = (with_legend(j), "page")  # keyed by the label itself: there is no figure item
                # a table's label is printed over it; a figure may be anywhere on the page
                items[j].parts = tuple(i for i in range(j, len(items)) if items[i].page == items[j].page
                                       and i not in skip) if kind == "table" else ()
                claimed.add(label)
                continue
            # each piece goes to the nearest free label of its kind on the page, on a tie the one after it
            rivals = [i for i, (_, other) in free.items() if items[i].page == items[j].page and other == kind]
            parts = tuple(k for k in small if items[k].page == items[j].page and items[k].kind == kind
                          and min(rivals, key=lambda i: (abs(i - k), i < k)) == j)
            if parts:
                items[parts[0]].parts = parts
                out[parts[0]] = (with_legend(j), "pieces")
                claimed.add(label)

    # rule 7: leftover pictures are panels of the page's only captioned figure
    on_page: dict[int, list[int]] = {}
    for k, (cap, _) in out.items():
        if parse_label(cap, items[k].kind)[1] == "figure":
            on_page.setdefault(items[k].page, []).append(k)
    panels: set[int] = set()
    for page, (k, *others) in on_page.items():
        own = set(items[k].parts or (k,))
        left = {i for i, it in enumerate(items) if it.kind == "figure" and it.page == page and i not in out
                and i not in own and it.area >= PANEL_MIN_AREA}
        if others or items[k].kind != "figure" or not left:
            continue
        boxes = [items[i].box for i in own | left]
        around = (max(b[2] for b in boxes) - min(b[0] for b in boxes)) * (max(b[3] for b in boxes) - min(b[1] for b in boxes))
        if sum(items[i].area for i in own | left) >= PANEL_FILL * around:
            items[k].parts = tuple(sorted(own | left))
            panels |= left

    for k, (cap, how) in out.items():  # "... (C) Intra-population (Continued)" | page | "FIGURE 1 | proximity is ..."
        label = parse_label(cap, items[k].kind)
        over = next((j for j in labels if CONTINUED_LABEL_RE.search(cap) and items[j].page == items[k].page + 1
                     and parse_label(_label_text(items[j]), items[k].kind) == label), None)
        if over is not None:
            rest = with_legend(over)
            out[k] = (f"{CONTINUED_LABEL_RE.sub('', cap)} {rest[LABEL_RE.match(rest).end():].lstrip(' |.:')}", how)

    for k, caption in held.items():  # last resort: a Docling caption without a label
        if k not in panels:
            out.setdefault(k, (caption, "docling"))
    return out, [k for k in figs if k not in out and k not in panels]


def mention_end(text: str, label: str) -> int | None:
    """End offset of the first mention of the label in text, e.g. "Fig. 3b" or "Figs. 2 and 3" for Figure 3."""
    m = re.match(r"(Supplementary |Extended Data )?(Figure|Table) (S?\d+)", label)
    if not m:
        hit = re.search(rf"\b{re.escape(label)}\b", text) if label.startswith("Scheme ") else None
        return hit.end() if hit else None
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
    r"(?:[,;]|[a-z]-|(?<!\S)[^\s/.:]{1,8}/|\b(?:a|an|the|of|in|on|at|to|for|by|with|from|into|and|or|but|than|that|which|as|is|are|was|were|be"
    r"|been|this|these|those|their|its|our|between|both|not|we|can|may|will|has|have|had|after|before|during|while"
    r"|when|whereas|if|using|via|per|An|The))$")
REF_END = re.compile(r"\b(?:Figs?|Eqs?)\.$")  # "... as shown in Fig." | page | "5(d) and Fig. 7.": no sentence end
DEBRIS_RE = re.compile(r"(?:\s+[^\W_]){4,}$")  # "... applications. p t a µ a µ": the letters of an equation read after the text
# A margin definition in a review ("TPEF: two-photon excited fluorescence"), read in the middle of the text it sits beside
SIDEBAR_RE = re.compile(r"^[A-Z][\w +()/-]{0,30}\s?:\s[a-z]")


WHOLE = (0, 0, 1, 1)  # the box of an item whose place on the page is not known
EDGE = 0.012          # page fraction: two boxes this close are aligned or touching
# Running prose at the end of a cut paragraph and at the start of its other half; not an address, a reference or keywords
PROSE_END = re.compile(r"[a-z-]{2,}[, ]+[a-z-]{2,}[, ]+[a-z-]{2,}")
LOST_START = re.compile(r"(?!(?:van|von|den|der)\s)[a-z]{3,}")  # a plain word, not a term like "mRNA" or "scRNAseq"
PROSE_START = re.compile(r"(?!(?:van|von|de|den|der|di|du|la|le)\s)[a-z-]{2,}[, ]+\(?[a-z-]{2,}(?![^.]{0,60};)")


def _inside(box: tuple, zone: tuple) -> bool:
    """The middle of `box` lies in `zone`."""
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return zone[0] <= x <= zone[2] and zone[1] <= y <= zone[3]


def _caption_side(cap: tuple, box: tuple) -> bool:
    """`box` is the next column of the caption at `cap` (tops level), or the block right under it."""
    beside = abs(box[1] - cap[1]) <= EDGE and box[0] >= cap[2] - EDGE
    below = -EDGE <= box[1] - cap[3] <= 2 * EDGE and box[0] < cap[2] and cap[0] < box[2]
    return beside or below


def _glue(head: str, text: str) -> str:
    """`head` and its continuation; "mitochon-" + "drial" drops the hyphen, as the parser does at line ends."""
    return head[:-1] + text if re.search(r"[a-z]-$", head) else f"{head} {text}"


def _certain_cut(text: str) -> bool:
    return bool(CUT_END.search(text) or REF_END.search(text)) or text.count("(") > text.count(")")


MIN_OPEN = 60    # a shorter unfinished item is an axis label or a heading, not the start of a split paragraph
NUMBERED_HEADING = re.compile(r"\d+(?:\.\d+)+\.?\s+[A-Z][a-z]")  # "2.1.2 Therapy administrationMice were ...": a heading run into its text
PAGE_BAND = 0.07  # running headers, page numbers and margin watermarks are printed in the outer 7% of a page
CROP_PAD = 0.004  # a text box is tight on its letters: keep clear of descenders
MAX_ZONE = 0.6       # a "figure" box over more of the page than this is a scanned page, not a figure with text in it
MIN_OPEN_FOOT = 40  # ... unless it is the last text on its page
MIN_BODY = 100   # a finished paragraph this long ends the wait for a continuation


def _continues(text: str) -> bool:
    """Whether a part reads as the middle of a sentence: lowercase, or a bracket ("( p < 0.05), while ...", "[5-7]. The ...")."""
    return (text[:1].islower() or text[:1] in "[(") and not PANEL_RE.match(text)


def _running_title(texts: list[str]) -> str:
    """The running title fused onto the first paragraph of many pages (author manuscripts), given each page's first paragraph."""
    starts = Counter(" ".join(t.split()[:3]) for t in texts if len(t.split()) > 3)
    start, n = starts.most_common(1)[0] if starts else ("", 0)
    if n < 5 or n * 3 < len(texts):
        return ""
    same = [t.split() for t in texts if t.startswith(start)]
    size = next((i for i in range(len(min(same, key=len))) if len({t[i] for t in same}) > 1), 3)
    return " ".join(same[0][:size])


def paragraphs(items: list[Item]) -> dict[int, str]:
    """Body paragraphs by the index of their first part.

    Docling splits a paragraph at a page or column break, a figure or a display equation. A part is
    joined back onto the last paragraph left mid-sentence if it reads as a continuation, or if that
    paragraph was certainly cut ("... decreases glycolysis in") or stops on a word at the foot of a page with
    the part opening the next page, and the part after that is no better fit.
    Page numbers, running footers, footnotes, a figure with its caption and legend, and equations may
    sit in between ("[equation]" marks one); another full paragraph, a section heading, or more than two
    pages with body text on them, may not. Last, by position on the page: a paragraph still open at the
    foot of a column takes the unclaimed lowercase text that opens the next column or the next page (there
    also the first such text under a box of full sentences), and text printed above an open paragraph is
    not its end. A heading that the parser ran into the first words of its paragraph gives them back.
    """
    return _flow(items)[0]


def _flow(items: list[Item]) -> tuple[dict[int, str], dict[int, int]]:
    """(paragraphs, caption tails). A tail maps a text item to the caption it finishes: a caption cut
    mid-sentence takes the next lowercase part, unless a body paragraph has the better claim to it; where the
    layout is known, it takes the block beside or right under it instead. Text inside a figure's box, a panel
    legend after a caption and a margin glossary are not body text."""
    skip = _furniture(items)
    # index, text, right after an equation, right after a figure/caption, the cut caption right before it,
    # first part of a page that follows the last part of the page before with no heading between,
    # first part under a section heading
    body: list[tuple[int, str, bool, bool, int | None, bool, bool]] = []
    equation = floated = headed = section = False
    legend_page = 0  # the page of a bare "Figure 3" label: the text right after it is its legend
    lead = (-2, "")  # a heading the parser ran into the first words of its paragraph: "... probeNext, a two-" | "layered ..."
    panels_page = 0  # the page of the caption right before: an "a , ..." paragraph there is that caption's legend
    cut_caption: int | None = None
    tails: dict[int, int] = {}
    cut_on_page: dict[int, tuple] = {}  # captions cut mid-sentence on the current page, and the box of each with its title
    cap_box = WHOLE
    zones: dict[int, list[tuple]] = {}  # the boxes of figures and tables: text inside one is part of it
    for it in items:
        if it.kind in ("figure", "table") and it.box != WHOLE and it.area <= MAX_ZONE:
            zones.setdefault(it.page, []).append(it.box)
            if it.parts:
                left, top, right, bottom = zip(*(items[p].box for p in it.parts))
                zones[it.page].append((min(left), min(top), max(right), max(bottom)))
    prose = [(j, it) for j, it in enumerate(items) if it.kind == "text" and j not in skip and it.text.strip()]
    title = _running_title([it.text.strip() for (_, it), (_, before) in zip(prose[1:], prose) if it.page != before.page])
    for j, it in enumerate(items):
        text = PLOS_FIGURE_DOI.sub(" ", it.text).strip()
        if title and text.startswith(title + " "):
            text = text[len(title):].strip()
        if it.kind == "text":
            text = DEBRIS_RE.sub("", text)
        if cut_on_page and items[next(iter(cut_on_page))].page != it.page:
            cut_on_page = {}
        placed = it.box != WHOLE
        if it.kind == "formula":
            equation = True
        elif it.kind in ("figure", "table"):
            floated = True
        elif placed and it.kind in ("text", "header") and any(_inside(it.box, z) for z in zones.get(it.page, ())):
            pass  # an axis title, a panel heading, a table cell
        elif it.kind == "header" and not FURNITURE_HEADING_RE.search(text):
            headed = True
            if LABEL_RE.match(_label_text(it)):  # a "Figure 3" label read as a heading starts no section
                floated, legend_page = True, it.page if _bare_label(it) else 0
            else:
                section = True
                lead = (j, text) if text.endswith("-") or _certain_cut(text) else lead
        elif it.kind != "text" or j in skip or not text or re.fullmatch(r"[A-Za-z]", text):  # nor a panel letter read as text
            pass
        elif SIDEBAR_RE.match(text) and len(text) < 250 and not SENTENCE_END.search(text):
            pass
        elif it.linked or CAPTION_RE.match(_label_text(it)) or legend_page == it.page or (panels_page == it.page and PANEL_RE.match(text)):
            more = panels_page == it.page and placed and cap_box != WHOLE  # one block with the title over it
            cap_box = (min(cap_box[0], it.box[0]), min(cap_box[1], it.box[1]), max(cap_box[2], it.box[2]), max(cap_box[3], it.box[3])) if more else it.box
            panels_page = it.page
            cut_caption, floated = (j if _cut(text) else None), True
            legend_page = it.page if legend_page != it.page and _bare_label(it) else 0
            if cut_caption is not None and placed:
                cut_on_page[j] = cap_box
        elif placed and _continues(text) and (c := next((c for c in cut_on_page if _caption_side(cut_on_page[c], it.box)), None)) is not None:
            tails[j] = c  # the caption's second column, wherever the parser read it
            del cut_on_page[c]
            cut_caption = None if cut_caption == c else cut_caption
        else:
            turn = bool(body) and it.page == items[body[-1][0]].page + 1 and not headed
            if lead[0] == j - 1 and _continues(text):
                text = _glue(lead[1], text)
            if cut_caption is not None and placed and items[cut_caption].box != WHOLE and items[cut_caption].page == it.page:
                cut_caption = None  # the layout is known and this is not where that caption goes on
            cap = items[cut_caption].text.strip() if cut_caption is not None else ""
            # the caption's own: a lowercase start, a certain cut, or a legend that runs over the page ("... and isolated" | "CD3+ T cells ...")
            mine = bool(cap) and (_continues(text) or _certain_cut(cap) or bool(
                PANEL_RE.match(cap) and it.page == items[cut_caption].page + 1 and not headed and re.search(r"\s[A-Za-z]*[a-z]$", cap)))
            body.append((j, text, equation, floated, cut_caption if mine else None, turn,
                         section or bool(NUMBERED_HEADING.match(text))))
            equation, floated, headed, section, cut_caption, legend_page, panels_page = False, False, False, False, None, 0, 0

    out: dict[int, str] = {}
    ends: dict[int, int] = {}  # the last part of each paragraph
    waiting: int | None = None  # the paragraph left mid-sentence
    page = 0
    last: int | None = None  # the paragraph the part before this one went to
    for n, (j, text, equation, floated, caption, turn, section) in enumerate(body):
        if waiting is not None and items[j].page > page + 2 and last != waiting:
            waiting = None  # too far on, unless only figures and their captions lie between
        head = out.get(waiting, "")
        follows = n + 1 < len(body) and _continues(body[n + 1][1])  # two open ends, two parts: the caption's comes first
        sure = _certain_cut(items[caption].text.strip()) if caption is not None else False
        if caption is not None and (waiting is None or ((sure and follows) if _certain_cut(head) else (sure or follows))):
            tails[j] = caption
            continue
        if waiting is not None and equation and not _continues(text):
            out[waiting], waiting = f"{head} [equation]", None  # "... is given by" + equation; a new sentence follows
        if section and not _continues(text):
            waiting = None  # a new section starts: "... all p-" | RESULTS | "Figure 1 shows ..."
        key = j
        if waiting is not None and _continues(text):
            key = waiting
        elif waiting is not None and (_certain_cut(head) or (  # or "... tested on the remaining" | page | "25% (Fig. 4H)."
                turn and last == waiting and re.search(r"\s[A-Za-z]*[a-z]$", head))):
            a, b = items[ends[waiting]].box, items[j].box
            beside = WHOLE not in (a, b) and items[ends[waiting]].page == items[j].page and min(a[2], b[2]) > max(a[0], b[0])
            back = beside and b[3] <= a[1] + EDGE  # printed above it: read out of order
            if PANEL_RE.match(text) or back or follows:
                out[j] = text  # a legend, a footer or the other column got in between; the continuation comes later
                ends[j] = j
                continue
            key = waiting
        last = key
        ends[key] = j
        if key == j:
            out[j] = text
        else:
            out[key] = f"{head} [equation] {text}" if equation and not re.search(r"[a-z]-$", head) else _glue(head, text)
        # "Our topological maps were generated from ground" | page: short, but plain words at the foot of a page
        foot = (n + 1 < len(body) and items[body[n + 1][0]].page > items[j].page and len(out[key]) >= MIN_OPEN_FOOT
                and (_certain_cut(out[key]) or re.fullmatch(r"[A-Za-z][A-Za-z ,'-]*", out[key])))
        if (not SENTENCE_END.search(out[key]) or REF_END.search(out[key])) and (len(out[key]) >= MIN_OPEN or foot):
            waiting, page = key, items[j].page
        elif key == waiting or (len(text) >= MIN_BODY and not PANEL_RE.match(text) and not floated):
            waiting = None

    # Where the layout is known: a paragraph still unfinished, and a part still without its start that opens the next
    # column or page. The parser read something else in between (a reference list, a box, the other column first).
    placed = [j for j, text, *_ in body if items[j].box != WHOLE and len(text) >= MIN_OPEN_FOOT]

    def first_in_column(j: int, across: bool) -> bool:
        left, top, right, _ = items[j].box
        boxes = [items[i].box for i in placed if i != j and items[i].page == items[j].page]
        above = any(b[3] <= top + EDGE and min(right, b[2]) > max(left, b[0]) for b in boxes)
        return not above and not (across and any(b[2] <= left + EDGE for b in boxes))

    def last_on_page(j: int) -> bool:
        left, _, right, bottom = items[j].box
        return not any(b[0] >= right - EDGE or (b[1] >= bottom - EDGE and min(right, b[2]) > max(left, b[0]))
                       for b in (items[i].box for i in placed if i != j and items[i].page == items[j].page))

    def unfinished(k: int) -> bool:
        return (not SENTENCE_END.search(out[k]) or bool(REF_END.search(out[k]))) and len(out[k]) >= MIN_OPEN \
            and bool(PROSE_END.search(out[k][-80:])) and items[ends[k]].box != WHOLE

    def first_loose(o: int) -> bool:
        """Nothing read before `o` on its page lacks a start or an end: a box of full sentences may lie above it."""
        return not any(i != o and ends[i] < o and items[ends[i]].page == items[o].page and len(out[i]) >= MIN_OPEN_FOOT
                       and (PROSE_START.match(out[i]) or unfinished(i)) for i in out)

    for o in sorted(out):
        if o not in out or items[o].box == WHOLE or not PROSE_START.match(out[o]):
            continue
        page, left = items[o].page, items[o].box[0]
        heads = [k for k in out if k != o and unfinished(k) and (
            (items[ends[k]].page == page and items[ends[k]].box[2] <= left + EDGE and first_in_column(o, False))
            or (items[ends[k]].page == page - 1 and last_on_page(ends[k]) and (first_in_column(o, True) or first_loose(o))))]
        if heads:
            h = max(heads, key=lambda k: (items[ends[k]].page, items[ends[k]].box[0], items[ends[k]].box[1]))
            out[h], ends[h] = _glue(out[h], out.pop(o)), ends.pop(o)
    return out, tails


def find_citing(items: list[Item], label: str) -> list[int]:
    """Indices of body paragraphs that mention the label (see `paragraphs` for the text)."""
    return [j for j, text in paragraphs(items).items() if mention_end(text, label) is not None][:MAX_CITING]


def excerpt(text: str, end: int, limit: int = MAX_CITING_CHARS) -> str:
    """At most `limit` chars of a paragraph that include its mention ending at `end`; cuts are marked "…",
    and so is a start or an end that the parser lost (a paragraph it read out of order or in pieces)."""
    quote = _excerpt(text, end, limit)
    if PROSE_START.match(quote) or LOST_START.match(quote):
        quote = "… " + quote
    if len(quote) >= MIN_OPEN and not quote.endswith(("…", "[equation]", ":")) and not SENTENCE_END.search(quote):
        quote += " …"
    return quote


def _excerpt(text: str, end: int, limit: int) -> str:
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
        if it.kind == "header" and not CAPTION_RE.match(_label_text(it)) and not FURNITURE_HEADING_RE.search(it.text):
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


STAMP_INK = 128  # grey level: a proof stamp is printed far paler (222), real figures have ink far darker


def _stamp(image) -> bool:
    """A picture with no dark ink: the "ARTICLE IN PRESS" printed across a page that holds only a caption.
    Kept as a figure, it takes that caption from the real figure on the page before."""
    # shortcut: a figure drawn only in pale colours is dropped too; also require the stamp's text in the box if one turns up
    return image is not None and image.convert("L").getextrema()[0] > STAMP_INK


def _items(doc, pdf) -> list[Item]:
    """Docling items in reading order; `pdf` is the same file opened with pypdfium2."""
    from docling_core.types.doc import PictureItem, SectionHeaderItem, TableItem, TextItem

    items: list[Item] = []
    pos: dict[str, int] = {}
    for it, _level in doc.iterate_items():
        if not getattr(it, "prov", None):
            continue
        prov = it.prov[0]
        size, b = doc.pages[prov.page_no].size, prov.bbox
        top = b.to_top_left_origin(size.height)
        frame = (top.l / size.width, top.t / size.height, top.r / size.width, top.b / size.height)
        if isinstance(it, PictureItem) and _stamp(it.get_image(doc)):
            continue
        if isinstance(it, (PictureItem, TableItem)):
            area = abs((b.r - b.l) * (b.t - b.b)) / (size.width * size.height)
            kind = "table" if isinstance(it, TableItem) else "figure"
            item = Item(kind, prov.page_no, caption=WATERMARK_RE.sub(" ", it.caption_text(doc)).strip(), area=area,
                        ref=it, box=frame)
            if area >= MIN_PAGE_AREA:
                box = b.to_bottom_left_origin(size.height)
                text = pdf[prov.page_no - 1].get_textpage().get_text_bounded(
                    left=box.l, bottom=box.b, right=box.r, top=box.t)
                item.inner_caption = caption_in_text(text)
            items.append(item)
        elif isinstance(it, TextItem):
            # a display equation has no text without Docling's formula model; it only marks a gap in a paragraph
            kind = "header" if isinstance(it, SectionHeaderItem) else it.label.value if it.label in ("formula", "footnote") else "text"
            pos[it.self_ref] = len(items)
            items.append(Item(kind, prov.page_no, WATERMARK_RE.sub(" ", it.text).strip(), box=frame))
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


def crop_box(items: list[Item], k: int, margin: float) -> tuple[float, float, float, float]:
    """The box around the parts of figure `k` plus `margin`, as page fractions. Panel letters and axis titles sit
    just outside the picture boxes; a caption or body text that the margin reaches is kept out, a short heading
    that fits in it whole is kept, and a table's footnote right under it is taken in."""
    left, top, right, bottom = zip(*(items[p].box for p in items[k].parts))
    inner = (min(left), min(top), max(right), max(bottom))
    # shortcut: running headers and margin watermarks are not items, so the margin stays out of the page's outer
    # band; read them from the PDF text layer if a header ever sits lower than that
    l, t = max(inner[0] - margin, min(inner[0], PAGE_BAND)), max(inner[1] - margin, min(inner[1], PAGE_BAND))
    r, b = min(inner[2] + margin, max(inner[2], 1 - PAGE_BAND)), min(inner[3] + margin, max(inner[3], 1 - PAGE_BAND))
    reach = (l, t, r, b)
    skip = _furniture(items)
    for j, it in enumerate(items):
        if it.page != items[k].page or it.box == WHOLE or _inside(it.box, inner):
            continue
        x0, y0, x1, y1 = it.box
        text = it.text.strip()
        if it.kind == "footnote" and inner[3] - EDGE <= y0 <= reach[3] and x0 < reach[2] and reach[0] < x1:
            l, r, b = min(l, x0), max(r, x1 + CROP_PAD), max(b, y1 + CROP_PAD)
        if it.kind not in ("text", "header") or not text or j in skip:
            continue
        whole = inner[0] - margin <= x0 and inner[1] - margin <= y0 and x1 <= inner[2] + margin and y1 <= inner[3] + margin
        if whole and len(text) < MIN_OPEN and not CAPTION_RE.match(_label_text(it)):
            l, t, r, b = min(l, x0), min(t, y0 - CROP_PAD), max(r, x1), max(b, y1)
            continue  # "MSCs", "Test set performance for TissueNet models": a panel heading, also in the outer band
        if len(text) < MIN_OPEN_FOOT:
            continue
        if x0 < r and l < x1:  # shares columns with the figure: above or below it
            t = max(t, min(y1 + CROP_PAD, inner[1])) if y1 <= inner[1] + EDGE else t
            b = min(b, max(y0 - CROP_PAD, inner[3])) if y0 >= inner[3] - EDGE else b
        if y0 < b and t < y1:  # shares rows: beside it
            l = max(l, min(x1 + CROP_PAD, inner[0])) if x1 <= inner[0] + EDGE else l
            r = min(r, max(x0 - CROP_PAD, inner[2])) if x0 >= inner[2] - EDGE else r
    return l, t, r, b


def extract_figures(converter, pdf_path: Path) -> tuple[list[dict], list[str]]:
    """Return (figures, dropped). Each figure dict has the FigureMeta content fields plus a PIL `image`."""
    import pypdfium2 as pdfium

    from backend.ingestion.parser import decode_doc_glyphs

    doc = converter.convert(str(pdf_path)).document
    decode_doc_glyphs(doc, pdf_path)
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        items = _items(doc, pdf)
        captions, dropped_idx = assign_captions(items)
        paras = paragraphs(items)
        figures, dropped = [], [f"p{items[k].page} {items[k].kind} (no caption)" for k in dropped_idx]
        for k, (caption, how) in sorted(captions.items()):
            it = items[k]
            if it.parts or how == "page":
                image = pdf[it.page - 1].render(scale=2.0).to_pil()  # the scale of Docling's own crops
                if it.parts:
                    boxes = [items[p].box for p in it.parts]
                    w, h = image.size
                    left, top, right, bottom = crop_box(items, k, 0 if how == "page" else PANEL_MARGIN)
                    image = image.crop((int(left * w), int(top * h), int(right * w), int(bottom * h)))
                    if how == "page" and sum((r - l) * w < (b - t) * h for l, t, r, b in boxes) > len(boxes) / 2:
                        image = image.rotate(-90, expand=True)  # a landscape table printed sideways reads bottom to top
            else:
                image = it.ref.get_image(doc)
            if image is None:
                dropped.append(f"p{it.page} {it.kind} (no image)")
                continue
            label, kind = parse_label(caption, it.kind)
            cites = find_citing(items, label)
            figures.append(dict(
                kind=kind, label=label, caption=caption,
                citing="\n\n".join(excerpt(paras[j], mention_end(paras[j], label)) for j in cites),
                # where the text discusses it; manuscripts park figures after the references
                section=section_of(items, cites[0] if cites else k),
                page=it.page, how=how, image=image,
            ))
    finally:
        pdf.close()
    return figures, dropped
