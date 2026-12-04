from backend.ingestion.pdf_fetcher import MIN_PDF_SIZE
from scripts.bulk_ingest import find_pdf


def test_find_pdf_ignores_case_and_prefers_raw_over_backbone(tmp_path):
    (tmp_path / "backbone").mkdir()
    pdf = b"%PDF-" + b"x" * MIN_PDF_SIZE
    (tmp_path / "backbone" / "10.1158_0008-5472.can-04-3922.pdf").write_bytes(pdf)  # another paper's version
    raw = tmp_path / "10.1158_0008-5472.CAN-04-3922.pdf"
    raw.write_bytes(pdf)
    (tmp_path / "pmc_42.pdf").write_bytes(pdf)

    assert find_pdf({"doi": "10.1158/0008-5472.can-04-3922"}, tmp_path) == raw
    raw.unlink()
    assert find_pdf({"doi": "10.1158/0008-5472.CAN-04-3922"}, tmp_path).parent.name == "backbone"
    assert find_pdf({"doi": "10.1/none", "pmid": "42"}, tmp_path).name == "pmc_42.pdf"
    assert find_pdf({"doi": "10.1/none"}, tmp_path) is None
