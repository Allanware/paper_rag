import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.figures.extract import (
    CAPTION_RE, Item, assign_captions, caption_in_text, excerpt, find_citing, mention_end, paragraphs, parse_label,
)


def fig(page, caption="", area=0.3, kind="figure", caption_pos=None):
    return Item(kind, page, caption=caption, area=area, caption_pos=caption_pos)


def txt(page, text, kind="text", linked=False):
    return Item(kind, page, text, linked=linked)


# ── caption rules ───────────────────────────────────────────────────

def test_docling_caption_is_kept():
    items = [fig(1, "Figure 1. Setup."), txt(1, "Figure 1. Setup.", linked=True)]
    captions, dropped = assign_captions(items)
    assert captions == {0: ("Figure 1. Setup.", "docling")} and dropped == []


def test_short_docling_caption_gets_following_legend():
    items = [fig(2, "Figure 2.", caption_pos=1), txt(2, "Figure 2.", linked=True), txt(2, "Spectra of tissue.")]
    assert assign_captions(items)[0][0] == ("Figure 2. Spectra of tissue.", "docling")


def test_nih_heading_label_plus_legend_on_same_page():
    items = [fig(17), txt(17, "Figure 1.", kind="header"), txt(17, "Flowchart of the algorithm.")]
    assert assign_captions(items)[0] == {0: ("Figure 1. Flowchart of the algorithm.", "same_page")}


def test_docling_caption_without_label_yields_to_the_label_on_the_page():
    # Docling linked the running header; the real "Fig. 5." sits on the same page
    items = [fig(15, "Datta et al.: Fluorescence lifetime imaging"), txt(15, "Fig. 5."), txt(15, "Lifetime maps.")]
    assert assign_captions(items)[0] == {0: ("Fig. 5. Lifetime maps.", "same_page")}


def test_docling_caption_without_label_is_kept_when_nothing_else_fits():
    items = [fig(8, "Scheme I. Intuitive description of FLIM.")]
    assert assign_captions(items)[0] == {0: ("Scheme I. Intuitive description of FLIM.", "docling")}


def test_body_text_mention_is_not_a_caption():
    items = [fig(3), txt(3, "Figure 2 shows the average spectra for dysplastic tissue.")]
    captions, dropped = assign_captions(items)
    assert captions == {} and dropped == [0]


def test_full_page_figure_takes_caption_from_next_page():
    items = [fig(5), txt(6, "Figure 2. In vivo lifetime imaging.", kind="header"), txt(6, "A) timeline.")]
    assert assign_captions(items)[0] == {0: ("Figure 2. In vivo lifetime imaging. A) timeline.", "next_page")}


def test_next_page_label_already_taken_is_not_borrowed():
    items = [fig(18), fig(19), txt(19, "Figure 2.", kind="header"), txt(19, "Average spectra.")]
    captions, dropped = assign_captions(items)
    assert captions == {1: ("Figure 2. Average spectra.", "same_page")} and dropped == [0]


def test_two_orphans_cannot_take_the_same_next_page_label():
    items = [fig(5), fig(5), txt(6, "Figure 2. Lifetime maps.")]
    captions, dropped = assign_captions(items)
    assert list(captions) == [0] and dropped == [1]


def test_caption_printed_inside_the_figure_box():
    items = [Item("figure", 4, area=0.5, inner_caption="Fig. 3 | Segmentation without big data."),
             txt(4, "Figure 4. Another figure.")]
    captions, _ = assign_captions(items)
    assert captions == {0: ("Fig. 3 | Segmentation without big data.", "in_figure")}


def test_caption_in_text_starts_at_the_label_line():
    text = "0.2\n0.4\nTime (s)\nFig. 3 | State-of-the-art\nsegmentation does not\nrequire big data."
    assert caption_in_text(text) == "Fig. 3 | State-of-the-art segmentation does not require big data."
    assert caption_in_text("Figure 2 shows a\nplot") == ""


def test_logos_are_ignored_and_tables_prefer_table_labels():
    items = [fig(1, area=0.005), fig(4, kind="table"), txt(4, "Figure 3. A plot."), txt(4, "Table 1 Patients")]
    captions, dropped = assign_captions(items)
    assert captions == {1: ("Table 1 Patients", "same_page")} and dropped == []


# ── labels and citing paragraphs ────────────────────────────────────

@pytest.mark.parametrize("caption,expected", [
    ("FIGURE 1 | ATP and ATP-degrading enzymes", ("Figure 1", "figure")),
    ("Fig.  10. a) High-speed movie", ("Figure 10", "figure")),
    ("Supplementary  Figure  2. Frozen T cells", ("Supplementary Figure 2", "figure")),
    ("Table 1 Population characteristics", ("Table 1", "table")),
    ("Figure S3: Controls", ("Figure S3", "figure")),
    ("Figure 1 (a) System setup.", ("Figure 1", "figure")),
    ("Figure 1). Fluorescence lifetime of NADH.", ("Figure 1", "figure")),
    ("Extended Data Fig. 5 | CAR T cell phenotypes", ("Extended Data Figure 5", "figure")),
])
def test_parse_label(caption, expected):
    assert parse_label(caption, "figure") == expected


@pytest.mark.parametrize("text", [
    "Figure 1 shows a flowchart", "Figure 1a demonstrates the relationship",
    "Fig. 2(b), and the PT-OCT signal", "Figures 2 and 3 show", "Supplementary Fig. 6). Distribution",
])
def test_body_mentions_do_not_match_caption_pattern(text):
    assert not CAPTION_RE.match(text)


def test_find_citing_matches_the_right_number_and_kind():
    items = [txt(1, "As shown in Fig. 3b, lifetimes rise."), txt(1, "See Figs. 2 and 3."),
             txt(1, "Figure 13 is unrelated."), txt(1, "Table 3 lists donors."), txt(2, "Figure 3. Caption.")]
    assert find_citing(items, "Figure 3") == [0, 1]
    assert find_citing(items, "Table 3") == [3]


def test_find_citing_ignores_numbers_after_another_figure():
    items = [txt(1, "Exposure began (Fig. 4b, t =1 min)."), txt(1, "In Figs. 1c-1e, 2a and 3, cells shrink."),
             txt(1, "Figure 1A shows the setup."), txt(1, "See Figs. 2(e-f), 4c, and 5 and Figs. 6 to 7."),
             txt(1, "Figure 4e, curve 1 is flat.")]
    assert find_citing(items, "Figure 1") == [1, 2]
    assert find_citing(items, "Figure 3") == [1]
    assert find_citing(items, "Figure 5") == [3]
    assert find_citing(items, "Figure 7") == [3]
    panels = [txt(1, "As Figs. 3 D , 4, and 10 agree."), txt(1, "Figures 1C-D, 3A show it."), txt(1, "Fig. 3c-e, 4c-e and 6g.")]
    assert find_citing(panels, "Figure 10") == [0]
    assert find_citing(panels, "Figure 3") == [0, 1, 2]
    assert find_citing(panels, "Figure 6") == [2]


# ── API ─────────────────────────────────────────────────────────────

class StubStore:
    def __init__(self, metas):
        self.metas = metas

    def list_all(self):
        return self.metas


def meta(title, year, idx):
    return {"paper_title": title, "paper_year": year, "chunk_index": idx, "label": f"Figure {idx + 1}", "caption": ""}


def test_browse_sorts_newest_paper_first_and_pages(monkeypatch):
    from backend.figures import router
    from backend.main import app
    metas = [meta("Old", 2001, i) for i in range(30)] + [meta("New", 2024, i) for i in reversed(range(30))]
    monkeypatch.setattr(router, "get_figure_store", lambda: StubStore(metas))
    client = TestClient(app)

    first = client.get("/api/figures").json()
    assert (first["total"], first["pages"], len(first["items"])) == (60, 2, router.PAGE_SIZE)
    assert [m["chunk_index"] for m in first["items"][:3]] == [0, 1, 2]
    assert first["items"][0]["paper_title"] == "New"
    assert client.get("/api/figures?page=2").json()["items"][-1]["paper_title"] == "Old"
    assert client.get("/api/figures?q=" + "x" * 301).status_code == 422


def test_image_route_serves_files_and_blocks_traversal():
    import backend.config
    from backend.figures.router import figure_image
    images = backend.config.settings.figures_dir / "images" / "10.1_x"
    images.mkdir(parents=True)
    (images / "00.png").write_bytes(b"png")
    (backend.config.settings.figures_dir / "secret.txt").write_text("no")

    assert str(figure_image("10.1_x/00.png").path).endswith("00.png")
    for bad in ("../secret.txt", "10.1_x/../../secret.txt", "missing.png"):
        with pytest.raises(HTTPException):
            figure_image(bad)


def test_supplementary_mentions_do_not_cite_main_figures():
    assert mention_end("as in Supplementary Fig 4A-F.", "Figure 4") is None
    assert mention_end("see Extended Data Fig. 4a.", "Figure 4") is None
    assert mention_end("see Supporting Figure 4 and Fig. 4b.", "Figure 4") == len("see Supporting Figure 4 and Fig. 4b")
    assert mention_end("see Supplementary Fig. 4.", "Supplementary Figure 4") is not None
    assert mention_end("see Extended Data Fig. 4a.", "Extended Data Figure 4") is not None
    assert mention_end("see Fig. 4.", "Supplementary Figure 4") is None


# ── legends ─────────────────────────────────────────────────────────

def test_panel_legends_after_the_title_join_the_caption():
    items = [fig(4, "Figure 1. Establishing a biobank of organoids", caption_pos=1),
             txt(4, "Figure 1. Establishing a biobank of organoids", linked=True),
             txt(4, "(A) Diagram of the workflow."), txt(4, "(B and C) Bright-field images."), txt(4, "We next asked why.")]
    assert assign_captions(items)[0][0][0] == (
        "Figure 1. Establishing a biobank of organoids (A) Diagram of the workflow. (B and C) Bright-field images.")


def test_bare_label_takes_the_legend_past_the_figure_and_a_heading_title():
    # Docling linked the legend, which has no label, to the figure; "Figure 1." stands alone above it
    items = [txt(14, "Figure 1."), fig(14, "Graphical representation (a) of HER2.", caption_pos=2),
             txt(14, "Graphical representation (a) of HER2.", linked=True)]
    assert assign_captions(items)[0] == {1: ("Figure 1. Graphical representation (a) of HER2.", "same_page")}
    items = [txt(16, "Table 1"), txt(16, "Variables for normal and cancerous tissue", kind="header"), fig(16, kind="table")]
    assert assign_captions(items)[0][2][0] == "Table 1 Variables for normal and cancerous tissue"


def test_placeholder_caption_gives_way_to_the_one_on_the_next_page():
    hold = "Extended Data Fig. 1 | See next page for caption."
    items = [fig(20, hold, caption_pos=1), txt(20, hold, linked=True), txt(20, hold),
             txt(21, "Extended Data Fig. 1 | OMI of T cells.")]
    assert assign_captions(items)[0] == {0: ("Extended Data Fig. 1 | OMI of T cells.", "next_page")}
    title = "Figure 2). Fluorescence lifetime imaging:"
    items = [fig(9, title, caption_pos=1), txt(9, title, linked=True), txt(9, "Every pixel records a decay curve.")]
    assert assign_captions(items)[0][0][0] == "Figure 2). Fluorescence lifetime imaging: Every pixel records a decay curve."


def test_bare_labels_are_not_running_headers():
    # the next figure's label ends the first legend, though "Figure 1." and "Figure 2." differ only by a number
    items = [fig(9), txt(9, "Figure 1."), txt(9, "Redox images of control cells."), fig(9), txt(9, "Figure 2."),
             txt(9, "(a) Lifetime images of treated cells.")]
    assert assign_captions(items)[0] == {0: ("Figure 1. Redox images of control cells.", "same_page"),
                                         3: ("Figure 2. (a) Lifetime images of treated cells.", "same_page")}


def test_caption_cut_mid_sentence_takes_its_end_unless_body_text_has_the_better_claim():
    cap = "Fig 1. Histology. (F) FAD autofluorescence shows punctate"
    end = "signal from mitochondria. Scale bar = 50 um."
    # a page of legends: nothing else can own the next part
    items = [fig(5, cap, caption_pos=1), txt(5, cap, linked=True), fig(6), txt(6, end)]
    assert assign_captions(items)[0][0][0] == f"{cap} {end}" and paragraphs(items) == {}

    # a body paragraph waits for its own end: the caption takes the part only if it is the certain cut
    body = "Tumor tissue used to generate organoids was characterized, and autofluorescence images show packed"
    rest = "tumor cells with high NAD(P)H intensity (Fig 1E)."
    cut = cap + " signal in"
    items = [txt(4, body), fig(5, cut, caption_pos=2), txt(5, cut, linked=True), txt(6, "the mitochondria."), txt(6, rest)]
    assert assign_captions(items)[0][1][0] == f"{cut} the mitochondria." and paragraphs(items) == {0: f"{body} {rest}"}
    credit = "Fig 1. Histology. Reprinted with permission from Elsevier"
    items = [txt(4, body), fig(4, credit, caption_pos=2), txt(4, credit, linked=True), txt(4, rest)]
    assert assign_captions(items)[0][1][0] == credit and paragraphs(items) == {0: f"{body} {rest}"}

    # a caption that is only a title has no full stop, and is not cut
    title = [fig(3, kind="table"), txt(3, "Table 1 Population characteristics"), txt(3, "of the cells (Fig. 2).")]
    assert assign_captions(title)[0][0][0] == "Table 1 Population characteristics" and paragraphs(title) == {2: "of the cells (Fig. 2)."}


@pytest.mark.parametrize("caption,label", [
    ("S3: Example segmentations. Compare to Figure 4.", "Figure S3"),
    ("Validation of the pipeline Figure 2 Validation of the pipeline. Counts per well.", "Figure 2"),
])
def test_labels_without_the_usual_start(caption, label):
    captions, _ = assign_captions([fig(7, caption)])
    assert parse_label(captions[0][0], "figure")[0] == label
    assert not captions[0][0].startswith("Validation")


# ── paragraphs split by Docling ─────────────────────────────────────

FIRST = "The redox ratio of the resistant cells did not change after treatment, and the lifetime images show"


def test_paragraph_split_at_a_page_break_is_joined_back():
    items = [txt(4, FIRST), fig(5), txt(5, "Figure 2. Spectra.", linked=True),
             txt(5, "probes that differ (Fig. 2, ref. 7)."), txt(5, "this new paragraph ends.5"), txt(5, "next one starts here"),
             txt(6, "Then the measured ratio of the oxidized and the reduced mitochon-"), txt(7, "drial pool rose.")]
    assert paragraphs(items) == {0: FIRST + " probes that differ (Fig. 2, ref. 7).", 4: "this new paragraph ends.5",
                                 5: "next one starts here", 6: "Then the measured ratio of the oxidized and the reduced mitochondrial pool rose."}
    assert find_citing(items, "Figure 2") == [0]


def test_page_furniture_between_the_parts_is_passed_over():
    footer = "J Biophotonics. Author manuscript; available in PMC 2017 August 11."
    legend = "(A) Redox images of every treatment group, shown with the same color scale for all of the panels above."
    items = [txt(3, FIRST), txt(3, "H1169"), txt(3, footer), txt(3, "* Both authors contributed equally.", kind="footnote"),
             fig(4), txt(4, "Figure 3. Redox images.", linked=True), txt(4, legend),
             txt(4, "doi:10.1371/journal.pone.0170415.g003"), txt(4, "a clear drop (Fig. 3)."), txt(9, footer), txt(9, "H1175")]
    assert paragraphs(items)[0] == FIRST + " a clear drop (Fig. 3)."
    # another full paragraph ends the wait
    other = "Cells were plated at the same density in every well and imaged after two days in culture, as before."
    assert paragraphs([txt(3, FIRST), txt(3, other), txt(3, "a clear drop (Fig. 3).")])[0] == FIRST


def test_a_certain_cut_joins_what_follows_unless_the_part_after_fits_better():
    cut = "Cetuximab does not change the glycolysis rate in the first line, but it decreases glycolysis in"
    assert paragraphs([txt(8, cut), txt(9, "SCC61. The decrease is large.")]) == {0: cut + " SCC61. The decrease is large."}
    assert paragraphs([txt(8, FIRST), txt(9, "( p < 0.05), while others did not.")])[0].endswith("show ( p < 0.05), while others did not.")
    assert paragraphs([txt(8, FIRST), txt(9, "SCC61. The decrease is large.")])[0] == FIRST  # no sign of a cut: left alone
    got = paragraphs([txt(8, cut), txt(8, "Received 19 Apr 2021; revised 26 May 2021"), txt(9, "the second line (Fig. 5).")])
    assert got == {0: cut + " the second line (Fig. 5).", 1: "Received 19 Apr 2021; revised 26 May 2021"}


def test_equation_inside_a_paragraph_is_marked():
    intro = "The phase lifetime depends on the modulation frequency, and for a single exponential decay it is given by"
    eq = Item("formula", 5)
    assert paragraphs([txt(5, intro), eq, txt(5, "where f is the frequency (Fig. 4).")]) == {
        0: intro + " [equation] where f is the frequency (Fig. 4)."}
    assert paragraphs([txt(5, intro), eq, txt(5, "Immunofluorescence. Cells were fixed.")]) == {
        0: intro + " [equation]", 2: "Immunofluorescence. Cells were fixed."}


def test_excerpt_keeps_the_citing_sentence_of_a_long_paragraph():
    head = "Cells were imaged. " * 100
    text = head + "The system is shown in Fig. 1. Then more text."
    out = excerpt(text, mention_end(text, "Figure 1"), limit=200)
    assert out.startswith("… Cells") and out.endswith("shown in Fig. 1. …") and len(out) <= 206
    assert excerpt("Short. See Fig. 1.", 17) == "Short. See Fig. 1."
    early = "See Fig. 1 first. " + "More words here. " * 50
    assert excerpt(early, 10, limit=100).endswith(" …") and len(excerpt(early, 10, limit=100)) <= 102
