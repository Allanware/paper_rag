import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.figures.extract import (
    CAPTION_RE, Item, assign_captions, caption_in_text, crop_box, excerpt, find_citing, mention_end, paragraphs, parse_label,
)


WHOLE = (0, 0, 1, 1)  # place on the page not known


def fig(page, caption="", area=0.3, kind="figure", caption_pos=None, box=WHOLE):
    return Item(kind, page, caption=caption, area=area, caption_pos=caption_pos, box=box)


def txt(page, text, kind="text", linked=False, box=WHOLE):
    return Item(kind, page, text, linked=linked, box=box)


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
    items = [fig(8, "Intuitive description of FLIM.")]
    assert assign_captions(items)[0] == {0: ("Intuitive description of FLIM.", "docling")}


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
    items = [fig(5, area=0.05), fig(5, area=0.05), txt(6, "Figure 2. Lifetime maps.")]  # too small to be its panels
    captions, dropped = assign_captions(items)
    assert list(captions) == [0] and dropped == [1]


def test_caption_printed_inside_the_figure_box():
    items = [Item("figure", 4, area=0.5, inner_caption="Fig. 3 | Segmentation without big data."),
             txt(4, "Figure 4. Another figure.")]
    captions, _ = assign_captions(items)
    assert captions[0] == ("Fig. 3 | Segmentation without big data.", "in_figure")


def test_caption_in_text_starts_at_the_label_line():
    text = "0.2\n0.4\nTime (s)\nFig. 3 | State-of-the-art\nsegmentation does not\nrequire big data."
    assert caption_in_text(text) == "Fig. 3 | State-of-the-art segmentation does not require big data."
    assert caption_in_text("Figure 2 shows a\nplot") == ""


def test_logos_are_ignored_and_tables_prefer_table_labels():
    items = [fig(1, area=0.005), fig(4, kind="table"), txt(4, "Figure 3. A plot."), txt(4, "Table 1 Patients")]
    captions, dropped = assign_captions(items)
    assert captions[1] == ("Table 1 Patients", "same_page") and 0 not in captions and dropped == []


# ── figures Docling split up, linked wrongly or did not see ─────────

def test_small_pieces_on_a_page_make_one_figure_under_its_unclaimed_label():
    items = [fig(1, area=0.005),  # a logo: no label on its page
             txt(17, "Figure 4.", kind="header"), txt(17, "Tumor growth curves."),
             fig(17, area=0.02), fig(17, area=0.02), fig(17, area=0.02, kind="table"),
             txt(17, "Table 3", kind="header"), txt(17, "Variable weights", kind="header")]
    captions, dropped = assign_captions(items)
    assert captions == {3: ("Figure 4. Tumor growth curves.", "pieces"), 5: ("Table 3 Variable weights", "pieces")}
    assert items[3].parts == (3, 4) and items[5].parts == (5,) and dropped == []


def test_pieces_go_to_the_nearest_of_two_unclaimed_labels():
    items = [fig(2, area=0.01), fig(2, area=0.01), txt(2, "Figure 1. Normal tissue."),
             fig(2, area=0.01), txt(2, "Figure 2. Dysplastic tissue.")]
    captions, _ = assign_captions(items)
    assert captions == {0: ("Figure 1. Normal tissue.", "pieces"), 3: ("Figure 2. Dysplastic tissue.", "pieces")}
    assert items[0].parts == (0, 1) and items[3].parts == (3,)


def test_label_without_any_figure_takes_its_page_at_its_last_printing():
    items = [txt(9, "Table 1. Histological diagnosis."),  # the legend list
             txt(25, "Table 1", kind="header"), txt(25, "Histological diagnosis of 50 sites."), txt(25, "Normal 7")]
    captions, dropped = assign_captions(items)
    assert captions == {1: ("Table 1 Histological diagnosis of 50 sites.", "page")} and dropped == []
    assert items[1].parts == (1, 2, 3)  # a table is cropped from its label to the end of the page

    items = [txt(7, "Results of the study."), txt(7, "Figure 5. A plot Docling did not see.")]
    assert assign_captions(items)[0] == {1: ("Figure 5. A plot Docling did not see.", "page")} and items[1].parts == ()


def test_bare_label_takes_the_heading_read_before_it():
    items = [txt(25, "Confusion Matrix: Two-Group Classification", kind="header"), fig(25, kind="table"),
             txt(25, "Table 3", kind="header")]
    assert assign_captions(items)[0] == {1: ("Table 3 Confusion Matrix: Two-Group Classification", "same_page")}
    items[0] = txt(25, "NIH-PA Author Manuscript", kind="header")
    assert assign_captions(items)[0] == {1: ("Table 3", "same_page")}


def test_caption_inside_the_box_beats_a_link_to_the_next_figures_caption():
    items = [Item("figure", 5, caption="Fig. 3 Redox ratio.", caption_pos=1, area=0.14, inner_caption="Fig. 2 SHG images."),
             txt(5, "Fig. 3 Redox ratio.", linked=True), fig(5, area=0.37)]
    captions, dropped = assign_captions(items)
    assert captions == {0: ("Fig. 2 SHG images.", "in_figure"), 2: ("Fig. 3 Redox ratio.", "same_page")} and dropped == []


def test_placeholder_inside_the_box_is_not_a_caption():
    items = [Item("figure", 22, caption="Extended Data Fig. 3 | See next page for caption.", area=0.6,
                  inner_caption="Extended Data Fig. 3 | See next page for caption."),
             txt(23, "Extended Data Fig. 3 | T cell characteristics.")]
    assert assign_captions(items)[0] == {0: ("Extended Data Fig. 3 | T cell characteristics.", "next_page")}


def test_heading_that_ends_in_the_label_starts_the_caption():
    items = [fig(4, area=0.5), txt(4, "CellProfiler overview and features Figure 1", kind="header"),
             txt(4, "CellProfiler overview and features. (a) Main interface.")]
    captions, _ = assign_captions(items)
    assert captions == {0: ("Figure 1 CellProfiler overview and features. (a) Main interface.", "same_page")}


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


def test_search_drops_hits_the_reranker_scores_as_irrelevant(monkeypatch):
    from types import SimpleNamespace
    from backend.figures import router
    from backend.main import app

    class Store:
        def search(self, q, top_k):
            return [SimpleNamespace(metadata=meta(t, 2020, 0)) for t in ("Filler", "Match")]

    class Reranker:
        def rerank(self, q, texts, top_k):
            return [(1, 0.9), (0, 0.003)]

    monkeypatch.setattr(router, "get_figure_store", Store)
    monkeypatch.setattr(router, "get_reranker", Reranker)

    got = TestClient(app).get("/api/figures?q=zebrafish").json()
    assert ([m["paper_title"] for m in got["items"]], got["total"]) == (["Match"], 1)


def test_a_rebuilt_figure_with_a_new_picture_gets_a_new_url(tmp_path, monkeypatch):
    from PIL import Image
    from scripts import build_figure_library as lib

    class Store:
        def add_chunks(self, texts, metas):
            self.metas = metas

    def build(colour):
        figure = dict(kind="figure", label="Figure 7", caption="Figure 7. Tracking.", citing="", section="", page=30,
                      how="docling", image=Image.new("RGB", (8, 8), colour))
        monkeypatch.setattr(lib, "extract_figures", lambda converter, pdf: ([figure], []))
        store = Store()
        lib.build_paper({"doi": "10.1/x"}, tmp_path / "x.pdf", None, store, tmp_path)
        m = store.metas[0]
        assert (tmp_path / m.image).is_file() and (tmp_path / m.thumb).is_file()
        return m.image, m.thumb

    stamp, plot = build("white"), build("black")
    assert stamp[0] != plot[0] and stamp[1] != plot[1]  # browsers and the CDN keep the picture at a URL for a day
    assert build("black") == plot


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

    # both cut for certain and two parts follow: the caption's comes first
    items = [txt(4, body + " in"), fig(5, cut, caption_pos=2), txt(5, cut, linked=True), txt(6, "the mitochondria."), txt(6, rest)]
    assert assign_captions(items)[0][1][0] == f"{cut} the mitochondria." and paragraphs(items) == {0: f"{body} in {rest}"}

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
    assert paragraphs([txt(8, FIRST), txt(8, "SCC61. The decrease is large.")])[0] == FIRST  # no sign of a cut: left alone
    got = paragraphs([txt(8, cut), txt(8, "Received 19 Apr 2021; revised 26 May 2021"), txt(9, "the second line (Fig. 5).")])
    assert got == {0: cut + " the second line (Fig. 5).", 1: "Received 19 Apr 2021; revised 26 May 2021"}


def test_paragraph_open_at_the_foot_of_a_page_takes_the_part_that_opens_the_next():
    nxt = "25% of the cells (Fig. 4H)."
    assert paragraphs([txt(8, FIRST), fig(9), txt(9, nxt)]) == {0: f"{FIRST} {nxt}"}
    assert paragraphs([txt(8, FIRST), txt(9, "Methods", kind="header"), txt(9, nxt)])[0] == FIRST  # a new section
    assert paragraphs([txt(8, FIRST), txt(9, "(A) Images of the tumor.")])[0] == FIRST  # a panel legend
    assert paragraphs([txt(8, FIRST), txt(9, "A legend of the figure."), txt(9, "the rest of it.")])[0] == f"{FIRST} the rest of it."
    assert paragraphs([txt(8, FIRST[:-5] + " 12"), txt(9, nxt)])[0].endswith(" 12")  # a reference list entry, not a cut word


def test_a_pale_proof_stamp_is_not_a_picture():
    from PIL import Image, ImageDraw
    from backend.figures.extract import _stamp
    stamp = Image.new("RGB", (120, 40), "white")
    ImageDraw.Draw(stamp).text((5, 10), "ARTICLE IN PRESS", fill=(222, 222, 222))
    plot = stamp.copy()
    ImageDraw.Draw(plot).line((5, 35, 115, 35), fill="black")  # an axis drawn under the stamp
    assert _stamp(stamp) and not _stamp(plot) and not _stamp(None)


def test_watermarks_and_a_fused_running_title_are_removed():
    from backend.figures.extract import WATERMARK_RE
    stamp = ("available under aCC-BY-NC-ND 4.0 International license. (which was not certified by peer review) is the "
             "author/funder, who has granted bioRxiv a license to display the preprint in perpetuity. It is made bioRxiv "
             "preprint doi: https://doi.org/10.1101/2025.10.24.684274; this version posted January 5, 2026. The copyright "
             "holder for this preprint")
    assert WATERMARK_RE.sub(" ", f"We imaged cells. {stamp}").strip() == "We imaged cells."
    assert WATERMARK_RE.sub(" ", "a match. ARTICLE IN PRESS").strip() == "a match."

    words = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]
    items = []
    for page, word in enumerate(words, 1):  # every page opens with the running title fused onto the rest of a sentence
        items += [txt(page, f"Lifetime flow cytometry {word} ends the sentence."),
                  txt(page, f"A full paragraph about {word} that is cut at the foot of the page and goes on with")]
    assert paragraphs(items)[1] == "A full paragraph about alpha that is cut at the foot of the page and goes on with " \
                                   "beta ends the sentence."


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


# ── schemes, continued figures, wrapped titles, panels ──────────────

def test_scheme_is_a_label_of_its_own():
    items = [fig(1, "Scheme I. Intuitive description of FLIM."), txt(1, "FLIM is outlined in Scheme I, where the lifetime sets the phase.")]
    assert parse_label(assign_captions(items)[0][0][0], "figure") == ("Scheme I", "figure")
    assert find_citing(items, "Scheme I") == [1] and mention_end("as in Scheme II.", "Scheme I") is None


def test_continued_label_takes_the_legend_printed_under_it():
    # the box holds only "FIGURE 3 (Continued)"; the legend follows the same heading overleaf
    items = [Item("figure", 7, area=0.5, inner_caption="FIGURE 3 (Continued)"),
             txt(8, "FIGURE 3 (Continued)", kind="header"), txt(8, "NAD(P)H lifetime is sensitive to inhibition.")]
    assert assign_captions(items)[0] == {0: ("FIGURE 3 NAD(P)H lifetime is sensitive to inhibition.", "next_page")}
    items[0].inner_caption = "FIGURE 1 | Population density analysis of single cells. (C) Intra-population (Continued)"
    assert assign_captions(items)[0][0][1] == "in_figure"  # a whole caption that runs on overleaf stays


def test_title_wrapped_onto_a_second_line_is_kept_before_the_panel_legends():
    items = [fig(10, "Figure 6. BC Organoids Allow In Vitro", caption_pos=1), txt(10, "Figure 6. BC Organoids Allow In Vitro", linked=True),
             txt(10, "Drug Screening"), txt(10, "(A) Scheme of the pathway."), txt(10, "Body text that follows the legend.")]
    assert assign_captions(items)[0][0][0] == "Figure 6. BC Organoids Allow In Vitro Drug Screening (A) Scheme of the pathway."


def test_title_line_ending_in_the_label_is_a_caption_not_body_text():
    items = [fig(9), txt(9, "CellProfiler analysis of a translocation assay Figure 4"),
             txt(9, "CellProfiler analysis of a translocation assay. (a) Example images.")]
    assert assign_captions(items)[0][0] == ("Figure 4 CellProfiler analysis of a translocation assay. (a) Example images.", "same_page")
    assert 1 not in paragraphs(items)


def test_leftover_pictures_beside_the_only_captioned_figure_are_its_panels():
    def panel(top, caption="", area=0.08):
        return Item("figure", 6, caption=caption, area=area, box=(0.2, top, 0.6, top + 0.2))

    # Docling cut the figure into three and linked the caption to the first; a publisher icon is no panel
    items = [panel(0.1, "Fig. 5 | Models."), panel(0.3), panel(0.5, "the human annotator"), panel(0.8, area=0.006)]
    captions, dropped = assign_captions(items)
    assert list(captions) == [0] and items[0].parts == (0, 1, 2) and dropped == []

    items = [panel(0.1, "Fig. 5 | Models."), panel(0.3, "Fig. 6 | More."), panel(0.5)]  # whose panel? nobody's
    assert assign_captions(items)[1] == [2] and items[0].parts == ()

    items = [panel(0.0, "Fig. 5 | Models.", area=0.04), panel(0.8, area=0.04)]  # far apart: another picture
    assert assign_captions(items)[1] == [1] and items[0].parts == ()


def test_section_heading_closes_the_paragraph_left_open_above_it():
    items = [txt(3, "Exact p-values were computed for every comparison between the groups, all p-"),
             txt(3, "Results", kind="header"), txt(3, "Figure 1 shows multiphoton FLIM images of control cells.")]
    assert len(paragraphs(items)) == 2
    items[1] = txt(3, "Figure 5 continued", kind="header")  # a label read as a heading starts no section
    assert len(paragraphs(items)) == 1
    items[1:] = [txt(3, "2.1.2 Therapy administrationMice were randomized into groups and the antibody was provided"),
                 txt(4, "by the manufacturer.")]  # a heading run into its text; the next part is that paragraph's
    assert paragraphs(items)[1].endswith("was provided by the manufacturer.") and len(paragraphs(items)) == 2


def test_page_turn_does_not_join_after_a_unit():
    items = [txt(4, "Representative image at a depth of 40 µm below the tissue surface, at 780 nm. Bar, 30 µm"),
             txt(5, "Representative MPLSM images of the dysplastic epithelium.")]
    assert len(paragraphs(items)) == 2


# ── what sits between the halves of a paragraph ─────────────────────

OPEN = "Because the majority of the fluorescence that is emitted by these cells"


def test_margin_definition_is_passed_over():
    items = [txt(5, OPEN), txt(5, "Anabolic: describes a process in which simple molecules build complex ones"),
             txt(6, "in the blue range is produced by protein-bound NADH.")]
    assert paragraphs(items) == {0: OPEN + " in the blue range is produced by protein-bound NADH."}


def test_legend_under_a_bare_label_is_not_body_text():
    items = [txt(7, OPEN), fig(8), txt(8, "FIGURE 3", kind="header"), txt(8, "In vivo images of immune cells. Scale bar 25 um."),
             txt(8, "comes from NADH. The masks were of high quality.")]
    assert paragraphs(items) == {0: OPEN + " comes from NADH. The masks were of high quality."}
    assert assign_captions(items)[0][1] == ("FIGURE 3 In vivo images of immune cells. Scale bar 25 um.", "same_page")


def test_bold_letter_legend_is_a_legend_not_a_continuation():
    items = [txt(7, OPEN), fig(7, "Fig. 3 | OMI finds the timeframe for editing.", caption_pos=2),
             txt(7, "Fig. 3 | OMI finds the timeframe for editing.", linked=True),
             txt(7, "a , Experimental timeline. b , c , Editing efficiency."), txt(8, "is blue (Fig. 3a).")]
    assert paragraphs(items)[0] == OPEN + " is blue (Fig. 3a)."
    assert assign_captions(items)[0][1][0] == "Fig. 3 | OMI finds the timeframe for editing. a , Experimental timeline. b , c , Editing efficiency."


def test_reference_cut_after_fig_and_equation_letters_after_the_text():
    items = [txt(13, "The estimated sample temperatures for these modulation frequencies are as shown in Fig. 0 T 0 L 0 λ"),
             txt(14, "5(d) and Fig. 7. By comparing them, the model holds.")]
    assert list(paragraphs(items).values()) == [
        "The estimated sample temperatures for these modulation frequencies are as shown in Fig. 5(d) and Fig. 7. By comparing them, the model holds."]


def test_short_line_of_plain_words_at_the_foot_of_a_page_is_left_open():
    items = [txt(1, "Our topological maps were generated from ground"), txt(2, "a"), txt(2, "truth masks, drawn by a human annotator.")]
    assert paragraphs(items) == {0: "Our topological maps were generated from ground truth masks, drawn by a human annotator."}
    items[0] = txt(1, "1083-3668/2011/16(12)/126003/9/$25.00 C 2011 SPIE")  # a copyright line is not
    assert len(paragraphs(items)) == 2


def test_reference_of_an_nih_manuscript_is_a_finished_sentence():
    items = [txt(9, "Balu M, Mazhar A, Hayakawa CK. Imaging human skin. Biophys J. 2013; 104:258-67. [PubMed: 23332078]"),
             txt(9, "precancerous tissues. Depth-dependent values are shown.")]
    assert len(paragraphs(items)) == 2


def test_caption_continued_under_its_label_on_the_next_page():
    cut = "FIGURE 1 | Population density analysis of single cells. (C) Intra-population (Continued)"
    items = [Item("figure", 5, area=0.5, inner_caption=cut), txt(6, "FIGURE 1 | proximity is the distance between cells."), txt(6, OPEN)]
    assert assign_captions(items)[0][0][0] == \
        "FIGURE 1 | Population density analysis of single cells. (C) Intra-population proximity is the distance between cells."
    cut = "FIGURE 1 | Population density analysis of single cells. (A) Images. (C) Intra-population (Continued )"
    items = [fig(4, cut, caption_pos=1), txt(4, cut, linked=True),
             txt(5, "FIGURE 1 (Continued)", kind="header"), txt(5, "proximity is the distance between cells."), txt(5, "cells in each well.")]
    assert assign_captions(items)[0][0][0].endswith("(C) Intra-population proximity is the distance between cells.")
    assert paragraphs(items) == {4: "cells in each well."}


# ── where the page layout is known ──────────────────────────────────

LEFT, RIGHT = (0.07, 0.4, 0.49, 0.45), (0.51, 0.06, 0.93, 0.2)  # the foot of the text in one column, the top of the next


def test_text_inside_a_figure_box_is_part_of_the_figure():
    items = [txt(3, OPEN, box=(0.07, 0.1, 0.49, 0.2)), fig(3, box=(0.07, 0.3, 0.49, 0.6)),
             txt(3, "Within-human agreement across the test images", box=(0.1, 0.35, 0.3, 0.36)),
             txt(3, "is blue.", box=(0.07, 0.7, 0.49, 0.72))]
    assert paragraphs(items) == {0: OPEN + " is blue."}


def test_second_column_of_a_caption_is_found_by_its_place_not_its_order():
    caption = "Fig. 4 | A human-in-the-loop approach. a , Pipeline. On each new image, the"
    items = [txt(4, OPEN, box=(0.07, 0.8, 0.49, 0.9)), fig(5, caption, caption_pos=2, box=(0.1, 0.05, 0.9, 0.5)),
             txt(5, caption, linked=True, box=(0.07, 0.52, 0.49, 0.6)),
             txt(5, "are improved by training. We see a similar scaling.", box=(0.07, 0.65, 0.49, 0.7)),
             txt(5, "latest model was applied and the curator added masks.", box=(0.51, 0.52, 0.93, 0.6))]
    assert paragraphs(items) == {0: OPEN + " are improved by training. We see a similar scaling."}
    assert assign_captions(items)[0][1][0] == caption + " latest model was applied and the curator added masks."


def test_paragraph_cut_at_a_column_break_finds_its_end_past_what_was_read_between():
    head = "Statistical Analyses. Rank-sum tests compared the thickness of the epithelia between normal, low-grade, and high-grade"
    refs = [txt(6, f"{name} (1996) A long study of the fluorescence of normal and precancerous tissue. Anticancer Res 16:741-749.", box=(0.08, 0.46 + n / 50, 0.49, 0.47 + n / 50))
            for n, name in enumerate(["Gulledge CJ, Dewhirst MW", "Drezek R, Brookner C", "Ramanujam N, Kortum RR"])]
    tail = txt(6, "tissues (unpaired comparison). All tests were two-sided.", box=RIGHT)
    items = [txt(6, head, box=LEFT), *refs, tail]
    assert paragraphs(items)[0] == head + " tissues (unpaired comparison). All tests were two-sided." and len(paragraphs(items)) == 4

    tail.page, tail.box = 7, (0.07, 0.06, 0.49, 0.2)  # over the page: only from the last text of the page before
    assert len(paragraphs(items)) == 5
    assert paragraphs([refs[0], txt(6, head, box=(0.51, 0.8, 0.93, 0.9)), tail])[1].endswith("high-grade tissues (unpaired comparison). All tests were two-sided.")


def test_quote_that_lost_its_start_or_end_is_marked():
    assert excerpt("tissues (unpaired comparison). All tests were two-sided.", 10) == "… tissues (unpaired comparison). All tests were two-sided."
    assert excerpt(OPEN, 10) == OPEN + " …"
    assert excerpt("lifetime ( τ 2 ). However, in low-grade pre-cancers (Fig. 3) it is longer.", 60).startswith("… lifetime")
    assert excerpt("aNSCs and qNSCs from the same culture were resuspended (Fig. 7).", 60).startswith("aNSCs")
    assert excerpt("The index was calculated as follows: [equation]", 10).endswith("[equation]")


def test_heading_run_into_the_first_words_of_its_paragraph_gives_them_back():
    items = [txt(8, "Simulations with the angled illumination probeNext, a two-", kind="header"),
             txt(8, "layered epithelial tissue model was established for the fluorescence simulations.")]
    assert paragraphs(items)[1].startswith("Simulations with the angled illumination probeNext, a twolayered epithelial")  # hyphen: as at any line end


def test_text_printed_above_the_open_paragraph_is_not_its_end():
    head = "Lifetimes were increased in all malignant cells (P<0.001), with the longest FAD lifetime observed in ER+/"
    items = [txt(6, head, box=(0.25, 0.77, 0.85, 0.88)), txt(6, "Figure 1a demonstrates the relationship.", box=(0.25, 0.37, 0.85, 0.46)),
             txt(7, "HER2- cells (P<0.001; Fig. 3c).", box=(0.25, 0.08, 0.85, 0.17))]
    assert paragraphs(items) == {0: f"{head} HER2- cells (P<0.001; Fig. 3c).", 1: "Figure 1a demonstrates the relationship."}
    url = "Reprints and permission information is available online at http://npg.nature.com/reprintsandpermissions/"
    assert len(paragraphs([txt(9, url), txt(9, "How to cite this article: Blacker, T. S. et al. Nat. Commun. 5:3936 (2014).")])) == 2


def test_paragraph_open_at_the_foot_of_a_page_goes_on_after_a_box_of_full_sentences():
    head = "Tracking of each organoid was achieved using an open-source tracking algorithm. All key parameters"
    line = "Median filter was applied to remove noise from every image of the series (kernel size: 25 pixels)."
    rest = "were initially chosen by visual inspection of the tracking results for the control series."
    items = [txt(5, head, box=(0.19, 0.78, 0.81, 0.93)), txt(6, "Algorithm 1 Organoid Segmentation", kind="header", box=(0.38, 0.08, 0.62, 0.09)),
             txt(6, line, box=(0.19, 0.11, 0.68, 0.13)), txt(6, rest, box=(0.19, 0.49, 0.81, 0.55))]
    assert paragraphs(items) == {0: f"{head} {rest}", 2: line}


def test_panel_legend_after_a_caption_takes_its_second_column_and_its_end_overleaf():
    title = "Fig. 3 | OMI identifies the optimal timeframe for genome editing."
    legend = "a , Experimental timeline. b , Editing efficiency. Crossed-out cells represent non-significant correlations"
    second = "( P > 0.05). e , Correlation between editing efficiency and OMI. Bars are mean and s.d."
    # the second column is level with the title, not with the legend under it
    items = [fig(7, title, caption_pos=1), txt(7, title, linked=True, box=(0.07, 0.82, 0.47, 0.83)),
             txt(7, legend, box=(0.07, 0.834, 0.48, 0.94)), txt(7, second, box=(0.51, 0.82, 0.94, 0.94))]
    assert assign_captions(items)[0][0][0] == f"{title} {legend} {second}" and paragraphs(items) == {}
    # a manuscript's figure page: the legend ends on the next page with a capital
    end = "CD3 + CD8 + T cells as compared with quiescent T cells. Error bars are not shown."
    items = [fig(20, title, caption_pos=1), txt(20, title, linked=True),
             txt(20, "( a ) Representative images. The ratio is decreased in activated bulk CD3 + and isolated"), txt(21, end)]
    assert assign_captions(items)[0][0][0].endswith(end) and paragraphs(items) == {}


def test_crop_margin_stops_at_the_caption():
    items = [fig(6, box=(0.2, 0.2, 0.5, 0.4)), fig(6, box=(0.5, 0.2, 0.8, 0.4)), txt(6, "b", box=(0.5, 0.185, 0.51, 0.195)),
             txt(6, "Fig. 5 | Human-in-the-loop models require minimal annotation.", box=(0.2, 0.41, 0.8, 0.45))]
    items[0].parts = (0, 1)
    assert crop_box(items, 0, 0.02) == pytest.approx((0.18, 0.18, 0.82, 0.406))
    items.append(txt(6, "Test set performance for TissueNet models a", box=(0.2, 0.185, 0.4, 0.195)))  # fits whole: kept
    assert crop_box(items, 0, 0.02)[1] == pytest.approx(0.18)
    items[0].box, items[-1].box = (0.2, 0.085, 0.5, 0.4), (0.2, 0.068, 0.4, 0.08)  # also when it reaches into the top of the page
    assert crop_box(items, 0, 0.02)[1] == pytest.approx(0.064)
    items[0].box = (0.2, 0.2, 0.5, 0.4)
    items[-1] = txt(6, "Confusion Matrix: Two-Group Classification", kind="header", box=(0.2, 0.17, 0.4, 0.19))  # would be cut
    assert crop_box(items, 0, 0.02)[1] == pytest.approx(0.194)
    # a running header is no item: the margin stays out of the top of the page; a table takes its footnote
    items = [fig(6, box=(0.1, 0.075, 0.4, 0.3), kind="table"),
             txt(6, "* Normal vs. low grade pre-cancer p<0.05", kind="footnote", box=(0.12, 0.305, 0.45, 0.315))]
    items[0].parts = (0,)
    assert crop_box(items, 0, 0.02) == pytest.approx((0.08, 0.07, 0.454, 0.32))
