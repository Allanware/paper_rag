# Backbone Paper Identification Method

## Purpose

Identify papers that are **not** first/last authored by Melissa Skala but form a common foundation across the Skala lab literature — i.e., papers cited frequently by multiple Skala lab papers.

## Method

### 1. Source Data

- **Corpus**: 84 papers from `scripts/skala_papers.json` where Melissa C. Skala is an author (11 first-author, 71 last-author, 2 other-position).
- **Identifier**: Each paper's DOI is used as the primary key.

### 2. Reference Extraction via Crossref API

For each of the 84 Skala lab papers:

1. Query `https://api.crossref.org/works/{doi}` to retrieve the `reference` array.
2. Each reference entry may include:
   - `DOI` (preferred identifier)
   - `article-title` or `unstructured` (fallback identifier)
   - `author`, `year`, `journal-title`, `volume`, `first-page`

**Rate limiting**: 0.5s delay between requests. Polite pool header: `User-Agent: SkalaLabAnalysis/1.0 (mailto:...)`.

### 3. Reference Deduplication

References are keyed by:
- `doi:{normalized_doi}` if a DOI is present (lowercased, URL prefixes stripped)
- `title:{lowercased_title[:120]}` as fallback for references without DOIs

### 4. Citation Counting

For each unique reference, count how many distinct Skala lab papers cite it.

### 5. Filtering

Papers are excluded if they meet any of these criteria:

- **DOI match**: The reference DOI matches a DOI in `skala_papers.json` (it's a Skala lab paper citing another Skala lab paper).
- **Author match**: After enriching the reference via Crossref, Melissa Skala appears as first or last author (catches Skala papers not in the vault).
- **Books**: References whose DOI matches book patterns (`10.1007/978-*`) or that lack a journal name are excluded from downloads.
- **Low citation count**: References cited by fewer than 5 Skala lab papers are excluded.

### 6. Enrichment

For each candidate (cited >= 3 times), the full Crossref metadata is fetched to obtain:
- Complete author list (given + family names)
- Full title
- Journal (container-title)
- Publication year

### 7. Output

Results are saved to `scripts/backbone_papers.json` sorted by descending citation count.

## Results Summary (2026-02-23)

- **Total unique references** across 84 papers: 2,630
- **References cited >= 5 times** (excluding Skala papers and books): ~40
- **Top backbone papers** are dominated by:
  - Foundational NADH/FAD autofluorescence biophysics (Chance 1979, Lakowicz 1992, Nakashima 1980)
  - Optical metabolic imaging methodology (Georgakoudi & Quinn 2012, Bird 2005, Varone 2014)
  - Cancer organoid model systems (Sachs 2018, Vlachogiannis 2018, Pasch 2019)
  - Photothermal OCT (Adler 2008)
  - Image analysis tools (Cellpose: Stringer 2021, Pachitariu 2022)

## Limitations

- Crossref does not always include reference lists (8 of 84 papers returned 0 references).
- References without DOIs are deduplicated by title, which may miss variants.
- Only open-access PDFs are downloadable via Unpaywall.

## Scripts

- `scripts/find_backbone_papers.py` — Runs the full pipeline above
- `scripts/download_backbone.py` — Downloads PDFs and integrates into `skala_papers.json`
