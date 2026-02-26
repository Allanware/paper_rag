# Frontend

React 19 + Vite + TypeScript + React Router 7.

## Development

```bash
npm install
npm run dev          # port 5173, proxies API to localhost:8001
```

## Production

```bash
npm run build        # creates dist/, served by FastAPI at port 8001
```

## Structure

```
src/
  App.tsx                  # Router setup (3 pages)
  api.ts                   # Axios client for backend API
  main.tsx                 # Entry point
  contexts/
    ProjectContext.tsx      # Global project scope state (shared across pages)
  pages/
    QueryPage.tsx          # Ask questions, see cited answers
    UploadPage.tsx         # Upload PDFs or add by DOI
    LibraryPage.tsx        # Browse projects and papers
  components/
    CitationCard.tsx       # Expandable citation with source context
    PaperList.tsx          # Paper table with metadata columns
    ScopeSelector.tsx      # Project scope dropdown
```

## Key dependencies

- `axios` — API calls
- `react-router-dom` v7 — client-side routing
- `react-markdown` + `rehype-raw` — rendering markdown answers with HTML

## API proxy (dev)

Vite proxies `/health`, `/query`, `/papers`, `/projects` to `http://localhost:8001` (see `vite.config.ts`).

## Page behaviors

- **Upload page**: progress timer, colored status banners (success/error/warning/duplicate), surfaces backend warnings. Inputs disabled during processing. Auto-selects Core Library when scope is "all".
- **Library page**: "All Papers" groups by Core Library + each project with headers/counts. Project view shows project papers first, then Core Library. Delete buttons are scope-aware (see `backend/management/CLAUDE.md`).
- **Query page**: sends question + optional project scope, renders markdown answer with expandable citation cards.
