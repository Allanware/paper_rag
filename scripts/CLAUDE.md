# Scripts

Bulk ingestion and one-time migration utilities. Run from repo root with `uv run python scripts/<script>.py`.

## Files

| Script | Purpose |
|--------|---------|
| `bulk_ingest.py` | 4-phase pipeline: discover core papers → discover backbone papers → download PDFs → ingest into vault |
| `discover_core.py` | PubMed search for Skala MC first/last author papers |
| `discover_backbone.py` | Crossref reference mining for frequently cited papers across the core set |
| `migrate_metadata.py` | One-time migration: legacy JSON files → layered catalog (core_papers.json + ingestion_log.json) |
| `build_figure_library.py` | Extract figures/tables (image, caption, citing text) from core-paper PDFs into `data/figures/` for the Figures tab. `--doi X [Y ...]` redoes those papers, `--rebuild` starts over; restart the backend afterwards |
| `migrate_core_metadata.py` | One-time migration: fix ChromaDB `projects` metadata for core papers (bulk ingestion stored `'["skala-lab"]'` instead of `'[]'`) |

## Common usage

```bash
uv run python scripts/bulk_ingest.py                                                    # full pipeline
uv run python scripts/bulk_ingest.py --skip-discover --skip-backbone --skip-download    # ingest only
```
