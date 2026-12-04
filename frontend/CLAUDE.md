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
    AuthContext.tsx       # Auth state (JWT, login/register/logout)
    ProjectContext.tsx    # Global project scope state (shared across pages)
  pages/
    LoginPage.tsx        # Login form
    RegisterPage.tsx     # Registration form
    QueryPage.tsx        # Ask questions, see cited answers
    UploadPage.tsx       # Upload PDFs or add by DOI
    LibraryPage.tsx      # Browse projects and papers
    FiguresPage.tsx      # Search/browse figures and tables of core papers
  components/
    MemberList.tsx       # Project member management panel
    CitationCard.tsx     # Expandable citation with source context
    PaperList.tsx        # Paper table with metadata columns
    ScopeSelector.tsx    # Project scope dropdown
```

## Key dependencies

- `axios` — API calls
- `react-router-dom` v7 — client-side routing
- `react-markdown` + `rehype-raw` — rendering markdown answers with HTML

## API proxy (dev)

Vite proxies `/health`, `/query`, `/papers`, `/projects` to `http://localhost:8001` (see `vite.config.ts`).

## Scope system

Two scopes, controlled by `ScopeSelector` chip bar (shared via `ProjectContext`):

| Scope | Meaning |
|-------|---------|
| `"core"` | Core Library — core papers only |
| `"<name>"` | Project — core + that project's papers |

## Page behaviors

### Query page (`QueryPage.tsx`)
- Scope selector: Core Library, project chips
- Scope → API mapping:
  - `"core"` → `query(question, { core_only: true })` — core papers only
  - project → `query(question, { project: scope })` — core + project papers
- Recent queries stored in `localStorage` (max 5), shown on input focus

### Upload page (`UploadPage.tsx`)
- Scope selector: Core Library, project chips
- Scope → API mapping:
  - `"core"` → `{ core: true }` — adds to Core Library
  - project → `{ project: scope }` — adds to project
- Two input methods: drag-and-drop / file picker (PDF only), or DOI text input
- Progress timer, colored status banners (success/error/warning/duplicate), surfaces backend warnings. Inputs disabled during processing.

### Library page (`LibraryPage.tsx` + `PaperList.tsx`)
- Scope selector: Core Library, project chips
- Scope → API mapping:
  - `"core"` → `listPapers({ scope: "core" })` — core papers only
  - project → `listPapers({ project: scope })` — core + project papers
- Papers grouped into sections with headers and counts
- Section order: project view shows project papers first, then Core Library
- Sortable by title (alpha) or year (default: year descending)
- Delete rules:
  - `"core"` view → delete allowed on core papers
  - project view → delete only on project-level papers (not core section)

## Authentication

Auth state managed by `AuthContext` (JWT in localStorage, auto-attaches to axios requests).

- Logged out: only Query page visible (core library only)
- Logged in: all pages visible, scope selector shows user's projects
- Admin: can see all projects, delete core papers

Login/Register pages at `/login` and `/register`. Protected routes redirect to `/login`.
