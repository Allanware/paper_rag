# Mobile-Responsive UI Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the frontend phone-friendly with read-only mobile mode and allow non-logged-in users to browse core library on desktop.

**Architecture:** CSS media queries at 768px handle layout changes. A `useIsMobile()` hook lets components conditionally hide write/management UI on mobile. Paper table switches to card layout on mobile via component logic.

**Tech Stack:** React 19, TypeScript, CSS media queries, `window.matchMedia`

**Spec:** `docs/plans/2026-03-10-mobile-responsive-design.md`

---

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `frontend/src/hooks/useIsMobile.ts` | Create | Hook returning boolean for mobile detection |
| `frontend/src/index.css` | Modify | Add `@media (max-width: 768px)` block |
| `frontend/src/App.tsx` | Modify | Hide Upload/Admin on mobile; open Library route to non-logged-in |
| `frontend/src/components/ScopeSelector.tsx` | Modify | Hide create/delete UI on mobile |
| `frontend/src/components/PaperList.tsx` | Modify | Card layout on mobile, hide management UI |
| `frontend/src/components/ProjectDetailPanel.tsx` | Modify | Hide all management UI on mobile |
| `frontend/src/pages/ProjectsPage.tsx` | Modify | Hide create project on mobile |
| `frontend/src/pages/LibraryPage.tsx` | Modify | Show core papers for non-logged-in users; remove page title |
| `frontend/src/pages/QueryPage.tsx` | Modify | Remove page title; inline search button |

---

## Task 1: Create `useIsMobile` hook

**Files:**
- Create: `frontend/src/hooks/useIsMobile.ts`

- [ ] **Step 1: Create the hook file**

```typescript
// frontend/src/hooks/useIsMobile.ts
import { useState, useEffect } from "react";

export default function useIsMobile(breakpoint = 768): boolean {
  const [isMobile, setIsMobile] = useState(
    () => window.innerWidth <= breakpoint
  );

  useEffect(() => {
    const mql = window.matchMedia(`(max-width: ${breakpoint}px)`);
    const handler = (e: MediaQueryListEvent) => setIsMobile(e.matches);
    mql.addEventListener("change", handler);
    setIsMobile(mql.matches);
    return () => mql.removeEventListener("change", handler);
  }, [breakpoint]);

  return isMobile;
}
```

- [ ] **Step 2: Verify it compiles**

Run: `cd frontend && npx tsc --noEmit`
Expected: No errors

- [ ] **Step 3: Commit**

```bash
git add frontend/src/hooks/useIsMobile.ts
git commit -m "feat: add useIsMobile hook for responsive breakpoint detection"
```

---

## Task 2: Open Library route to non-logged-in users (desktop fix)

**Files:**
- Modify: `frontend/src/App.tsx` (line 38)
- Modify: `frontend/src/pages/LibraryPage.tsx` (lines 6-12)

- [ ] **Step 1: Change Library route to not require login**

In `frontend/src/App.tsx`, change line 38 from:
```tsx
<Route path="/library" element={user ? <LibraryPage /> : <Navigate to="/login" />} />
```
to:
```tsx
<Route path="/library" element={<LibraryPage />} />
```

- [ ] **Step 2: Update LibraryPage to handle non-logged-in state**

`frontend/src/pages/LibraryPage.tsx` already has `const effectiveScope = user ? scope : "core"` and hides ScopeSelector when not logged in. Verify this works by checking that `PaperList` with `scope="core"` doesn't require auth.

Check `frontend/src/api.ts` — the `listPapers` call with `scope: "core"` must not send an auth header (or the backend must accept unauthenticated requests for core papers).

- [ ] **Step 3: Verify `listPapers` API works without auth for core scope**

Check the backend route. In `backend/retrieval/router.py` or `backend/management/router.py`, the `GET /papers` endpoint. If it requires auth, we need to make core-scope listing public.

Run: `curl http://localhost:8001/papers?scope=core` — should return papers without auth token.

If it fails with 401, modify the backend endpoint to allow unauthenticated access when `scope=core`.

- [ ] **Step 4: Verify in browser**

Run: `cd frontend && npm run dev`
Open http://localhost:5173/library while logged out — should show core papers.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/App.tsx frontend/src/pages/LibraryPage.tsx
git commit -m "feat: allow non-logged-in users to browse core library"
```

---

## Task 3: Remove page titles and inline search button

**Files:**
- Modify: `frontend/src/pages/QueryPage.tsx`
- Modify: `frontend/src/pages/LibraryPage.tsx`
- Modify: `frontend/src/index.css`

- [ ] **Step 1: Remove "Ask the Vault" title from QueryPage**

In `frontend/src/pages/QueryPage.tsx`, delete the line:
```tsx
<h1 className="page-title">Ask the Vault</h1>
```

- [ ] **Step 2: Make search button a square inline with the input**

Change the search form in `QueryPage.tsx` from separate input + button rows to an inline layout:

```tsx
<form onSubmit={handleSubmit}>
  <div className="search-wrapper">
    <input
      type="text"
      className="search-input"
      value={question}
      onChange={(e) => setQuestion(e.target.value)}
      onFocus={() => setShowRecent(true)}
      onBlur={() => setTimeout(() => setShowRecent(false), 150)}
      placeholder="What is the fluorescence lifetime of free NADH?"
    />
    {showRecent && recentQueries.length > 0 && (
      <ul className="recent-queries">
        {recentQueries.map((q, i) => (
          <li key={i} onMouseDown={() => handleSelectRecent(q)}>{q}</li>
        ))}
      </ul>
    )}
  </div>
  <div className="search-actions">
    <button type="submit" disabled={loading} className="btn btn-primary search-btn">
      {loading ? "..." : "Go"}
    </button>
  </div>
</form>
```

Then wrap `.search-wrapper` and `.search-actions` in a flex container. Restructure the form JSX:

```tsx
<form onSubmit={handleSubmit} className="search-form">
  <div className="search-row">
    <div className="search-wrapper">
      <input
        type="text"
        className="search-input"
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
        onFocus={() => setShowRecent(true)}
        onBlur={() => setTimeout(() => setShowRecent(false), 150)}
        placeholder="What is the fluorescence lifetime of free NADH?"
      />
      {showRecent && recentQueries.length > 0 && (
        <ul className="recent-queries">
          {recentQueries.map((q, i) => (
            <li key={i} onMouseDown={() => handleSelectRecent(q)}>{q}</li>
          ))}
        </ul>
      )}
    </div>
    <button type="submit" disabled={loading} className="btn btn-primary search-btn">
      {loading ? "..." : "Go"}
    </button>
  </div>
</form>
```

- [ ] **Step 3: Add CSS for inline search row**

Add to `frontend/src/index.css` (outside the media query, replacing `.search-actions`):

```css
.search-row {
  display: flex;
  gap: 0.5rem;
  align-items: flex-start;
  margin-bottom: 1.25rem;
}

.search-row .search-wrapper {
  flex: 1;
  margin-bottom: 0;
}

.search-btn {
  width: 44px;
  height: 44px;
  padding: 0;
  flex-shrink: 0;
  border-radius: var(--radius-lg);
}
```

Remove or override the old `.search-actions` margin since the button is now inline.

- [ ] **Step 4: Remove title from LibraryPage**

In `frontend/src/pages/LibraryPage.tsx`, delete:
```tsx
<h1 className="page-title">{label}</h1>
```

And remove the `label` variable since it's no longer used.

- [ ] **Step 5: Verify both pages**

- Query page (desktop + mobile): no title, search input with square "Go" button inline to its right
- Library page (desktop + mobile): no title, scope selector directly at top followed by paper list

- [ ] **Step 6: Commit**

```bash
git add frontend/src/pages/QueryPage.tsx frontend/src/pages/LibraryPage.tsx frontend/src/index.css
git commit -m "feat: remove page titles, inline square search button"
```

---

## Task 4: Mobile navigation — hide Upload/Admin, restructure nav

**Files:**
- Modify: `frontend/src/App.tsx` (lines 12-46)
- Modify: `frontend/src/index.css` (add mobile nav styles)

- [ ] **Step 1: Import and use `useIsMobile` in Shell**

In `frontend/src/App.tsx`, add import and use in Shell:

```tsx
import useIsMobile from "./hooks/useIsMobile";

function Shell() {
  const { user, logout } = useAuth();
  const isMobile = useIsMobile();
```

- [ ] **Step 2: Conditionally hide Upload and Admin links on mobile**

Wrap the Upload and Admin NavLinks:

```tsx
{user && !isMobile && <NavLink to="/upload">Upload</NavLink>}
{user && <NavLink to="/library">Library</NavLink>}
{user && <NavLink to="/projects">Projects</NavLink>}
{user?.is_admin && !isMobile && <NavLink to="/admin">Admin</NavLink>}
```

Also add Library link for non-logged-in users:

```tsx
{!user && <NavLink to="/library">Library</NavLink>}
```

Note: Reorder so Library always appears for both logged-in and not-logged-in users:

```tsx
<NavLink to="/" end>Query</NavLink>
<NavLink to="/library">Library</NavLink>
{user && !isMobile && <NavLink to="/upload">Upload</NavLink>}
{user && <NavLink to="/projects">Projects</NavLink>}
{user?.is_admin && !isMobile && <NavLink to="/admin">Admin</NavLink>}
```

- [ ] **Step 3: Add mobile nav CSS**

Append to `frontend/src/index.css`:

```css
/* ── Mobile Responsive ───────────────────────────────────────────── */
@media (max-width: 768px) {
  .app-shell {
    padding: 0.75rem 1rem;
  }

  .app-nav {
    flex-wrap: wrap;
  }

  .app-nav a {
    flex: 1;
    text-align: center;
    padding: 0.7rem 0.5rem;
    font-size: 0.85rem;
  }

  .user-header {
    width: 100%;
    order: -1;
    justify-content: flex-end;
    padding-bottom: 0.5rem;
    margin-left: 0;
    border-bottom: 1px solid var(--gray-100);
    margin-bottom: 0.25rem;
  }
}
```

- [ ] **Step 4: Verify in browser at 375px width**

Open dev tools, toggle mobile view (iPhone SE or 375px). Nav should show Query | Library | Projects as equal tabs. Upload and Admin should be hidden. User bar should sit above.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/App.tsx frontend/src/index.css
git commit -m "feat: mobile navigation — hide Upload/Admin, equal-width tabs"
```

---

## Task 5: Mobile ScopeSelector — read-only chips

**Files:**
- Modify: `frontend/src/components/ScopeSelector.tsx`

- [ ] **Step 1: Import `useIsMobile` and hide write UI**

```tsx
import useIsMobile from "../hooks/useIsMobile";

export default function ScopeSelector({ hideCore = false }: { hideCore?: boolean }) {
  const { projects, scope, setScope, handleCreateProject, handleDeleteProject } = useProject();
  const isMobile = useIsMobile();
  const [creating, setCreating] = useState(false);
  // ... rest unchanged
```

- [ ] **Step 2: Hide chip delete "x" and "+ New" button on mobile**

In the chip rendering, wrap the delete span:

```tsx
{projects.map((p) => (
  <button
    key={p.name}
    onClick={() => setScope(p.name)}
    className={`chip${scope === p.name ? " active" : ""}`}
  >
    {p.name}
    {!isMobile && (
      <span
        className="chip-delete"
        onClick={(e) => { e.stopPropagation(); handleDeleteProject(p.name); }}
        title={`Delete ${p.name}`}
      >
        x
      </span>
    )}
  </button>
))}
{!creating && !isMobile && (
  <button onClick={() => setCreating(true)} className="chip chip-new">
    + New
  </button>
)}
```

Also wrap the create form:

```tsx
{creating && !isMobile && (
  <form onSubmit={handleCreate} className="scope-create-form">
    {/* ... existing form content ... */}
  </form>
)}
```

- [ ] **Step 3: Verify at mobile width**

Chips should show but without "x" or "+ New". Tapping a chip still switches scope.

- [ ] **Step 4: Commit**

```bash
git add frontend/src/components/ScopeSelector.tsx
git commit -m "feat: read-only scope selector on mobile"
```

---

## Task 6: Mobile Library — card layout for papers

**Files:**
- Modify: `frontend/src/components/PaperList.tsx`
- Modify: `frontend/src/index.css`

- [ ] **Step 1: Import `useIsMobile` in PaperList**

At top of `frontend/src/components/PaperList.tsx`:

```tsx
import useIsMobile from "../hooks/useIsMobile";
```

- [ ] **Step 2: Create a `PaperCards` component for mobile**

Add above the `PaperTable` component in `PaperList.tsx`:

```tsx
function PaperCards({ papers }: { papers: PaperInfo[] }) {
  return (
    <div className="paper-cards">
      {papers.map((p) => (
        <div key={p.paper_id} className="paper-card">
          <div className="paper-card-title">
            <Markdown rehypePlugins={[rehypeRaw]} components={{ p: ({ children }) => <>{children}</> }}>
              {p.paper_title}
            </Markdown>
          </div>
          <div className="paper-card-meta">
            {p.paper_authors}{p.paper_year ? ` · ${p.paper_year}` : ""}
          </div>
        </div>
      ))}
    </div>
  );
}
```

- [ ] **Step 3: Use `useIsMobile` to switch between table and cards**

In the `PaperList` default export, add:

```tsx
export default function PaperList({ scope, isAdmin = false }: { scope: string; isAdmin?: boolean }) {
  const isMobile = useIsMobile();
  // ... existing state/hooks ...
```

Then replace `PaperTable` usage with conditional. In the single-section render:

```tsx
if (sections.length === 1 && scope === "core") {
  return isMobile ? (
    <PaperCards papers={sections[0].papers} />
  ) : (
    <PaperTable
      papers={sections[0].papers}
      sortKey={sortKey}
      sortDir={sortDir}
      toggleSort={toggleSort}
      onDelete={handleDelete}
      showDelete={canDelete(sections[0].name)}
    />
  );
}
```

In the multi-section render, replace `PaperTable` similarly and hide Members button on mobile:

```tsx
{sections.map((section) => (
  <div key={section.name} style={{ marginBottom: "2rem" }}>
    <h3 className="section-header">
      {section.name}
      <span className="count">({section.papers.length})</span>
      {!isMobile && section.name !== "Core Library" && (
        <button className="members-btn" onClick={() =>
          setMembersProject(membersProject === section.name ? null : section.name)
        }>
          Members
        </button>
      )}
    </h3>
    {!isMobile && membersProject === section.name && (
      <MemberList project={section.name} onClose={() => setMembersProject(null)} />
    )}
    {isMobile ? (
      <PaperCards papers={section.papers} />
    ) : (
      <PaperTable
        papers={section.papers}
        sortKey={sortKey}
        sortDir={sortDir}
        toggleSort={toggleSort}
        onDelete={handleDelete}
        showDelete={canDelete(section.name)}
      />
    )}
  </div>
))}
```

- [ ] **Step 4: Add paper card CSS**

Append inside the `@media (max-width: 768px)` block in `index.css`:

```css
  .paper-cards {
    display: flex;
    flex-direction: column;
    gap: 0.5rem;
  }

  .paper-card {
    background: #fff;
    border: 1px solid var(--gray-200);
    border-radius: var(--radius-md);
    padding: 0.75rem;
  }

  .paper-card-title {
    font-size: 0.9rem;
    font-weight: 600;
    color: var(--gray-900);
    line-height: 1.4;
    margin-bottom: 0.25rem;
  }

  .paper-card-meta {
    font-size: 0.8rem;
    color: var(--gray-500);
  }
```

Also add outside the media query (so cards are always styled but only rendered on mobile):

```css
/* Paper cards (mobile) — rendered conditionally by component */
.paper-cards {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.paper-card {
  background: #fff;
  border: 1px solid var(--gray-200);
  border-radius: var(--radius-md);
  padding: 0.75rem;
}

.paper-card-title {
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--gray-900);
  line-height: 1.4;
  margin-bottom: 0.25rem;
}

.paper-card-meta {
  font-size: 0.8rem;
  color: var(--gray-500);
}
```

- [ ] **Step 5: Verify at mobile width**

Library page should show paper cards (title + authors · year) instead of the table. No delete buttons, no Members button.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/components/PaperList.tsx frontend/src/index.css
git commit -m "feat: mobile paper card layout replacing table"
```

---

## Task 7: Mobile Projects — view-only, stacked layout

**Files:**
- Modify: `frontend/src/pages/ProjectsPage.tsx`
- Modify: `frontend/src/components/ProjectDetailPanel.tsx`
- Modify: `frontend/src/index.css`

- [ ] **Step 1: Make ProjectsPage hide create UI on mobile**

In `frontend/src/pages/ProjectsPage.tsx`, import hook and hide create button/form:

```tsx
import useIsMobile from "../hooks/useIsMobile";

export default function ProjectsPage() {
  const isMobile = useIsMobile();
  // ... existing state ...
```

In the JSX, wrap the "+ New project" button and create form:

```tsx
<div className="projects-header">
  <h2>Projects</h2>
  {!creating && !isMobile && (
    <button className="btn btn-primary" onClick={() => setCreating(true)}>+ New project</button>
  )}
</div>

{creating && !isMobile && (
  <form onSubmit={handleCreateProject} className="project-create-form">
    {/* ... existing form ... */}
  </form>
)}
```

- [ ] **Step 2: Pass `isMobile` to ProjectDetailPanel**

Add `readOnly` prop to the panel:

```tsx
{selectedNodeId && (
  <ProjectDetailPanel
    selectedNodeId={selectedNodeId}
    projects={projectData}
    allUsers={allUsers}
    currentUserId={user.id}
    isAdmin={user.is_admin}
    colorMap={colorMap}
    onColorChange={handleColorChange}
    onAddMember={handleAddMember}
    onRemoveMember={handleRemoveMember}
    onTransferCreator={handleTransferCreator}
    onDeleteProject={handleDeleteProject}
    onClose={() => setSelectedNodeId(null)}
    readOnly={isMobile}
  />
)}
```

- [ ] **Step 3: Update ProjectDetailPanel to respect `readOnly`**

In `frontend/src/components/ProjectDetailPanel.tsx`, add `readOnly` to Props:

```tsx
interface Props {
  // ... existing props ...
  readOnly?: boolean;
}
```

Add to destructuring:

```tsx
export default function ProjectDetailPanel({
  // ... existing ...
  readOnly = false,
}: Props) {
```

In the project-type branch, wrap management UI with `!readOnly`:

- Creator transfer picker: `{!readOnly && transferPicker && (...)}`
- Member remove buttons: `{!readOnly && canManage && !m.is_creator && (...)}` and same for admin remove
- Transfer & Leave button: `{!readOnly && m.is_creator && proj.isCreator && ...}`
- Add member UI: `{!readOnly && canManage && availableUsers.length > 0 && (...)}`
- Delete project button: `{!readOnly && canDelete && (...)}`

- [ ] **Step 4: Add mobile CSS for stacked projects layout**

Append inside the `@media (max-width: 768px)` block:

```css
  .projects-layout {
    flex-direction: column;
  }

  .project-detail-panel {
    width: 100%;
  }

  .project-create-form {
    flex-wrap: wrap;
  }
```

- [ ] **Step 5: Verify at mobile width**

Projects page should show graph full-width, detail panel below it. No "+ New project" button, no member management, no delete button.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/pages/ProjectsPage.tsx frontend/src/components/ProjectDetailPanel.tsx frontend/src/index.css
git commit -m "feat: mobile projects page — view-only, stacked layout"
```

---

## Task 8: General mobile CSS polish

**Files:**
- Modify: `frontend/src/index.css`

- [ ] **Step 1: Add remaining mobile styles**

Append inside the `@media (max-width: 768px)` block:

```css
  /* Prevent iOS zoom on input focus */
  input[type="text"],
  input[type="search"],
  input[type="email"],
  input[type="url"],
  input[type="password"],
  select,
  textarea {
    font-size: 16px;
  }

  /* Tap target minimums */
  .btn, .chip {
    min-height: 44px;
  }

  /* Drop zone padding */
  .drop-zone {
    padding: 1.5rem 1rem;
  }

  /* Scope create form stacking */
  .scope-create-form {
    flex-wrap: wrap;
  }

  .scope-create-form input {
    flex: 1;
    min-width: 120px;
  }

  /* Answer block overflow */
  .answer-block pre {
    max-width: 100%;
  }

  .answer-block table {
    display: block;
    overflow-x: auto;
  }

  /* Auth form mobile padding */
  .auth-page {
    padding: 0 1rem;
  }
```

- [ ] **Step 2: Verify overall mobile experience**

Check at 375px width:
- Query page: search input doesn't zoom on focus, square Go button inline
- Library: cards render, no table
- Projects: stacked layout, view-only
- Login/Register: forms are padded and usable
- All buttons have at least 44px tap height

- [ ] **Step 3: Commit**

```bash
git add frontend/src/index.css
git commit -m "feat: mobile CSS polish — tap targets, iOS zoom fix, overflow handling"
```

---

## Task 9: Final verification and cleanup

- [ ] **Step 1: Run TypeScript check**

Run: `cd frontend && npx tsc --noEmit`
Expected: No errors

- [ ] **Step 2: Run build**

Run: `cd frontend && npm run build`
Expected: Build succeeds with no errors

- [ ] **Step 3: Run backend tests to ensure nothing broke**

Run: `uv run pytest tests/ -v`
Expected: All tests pass

- [ ] **Step 4: Manual test matrix**

Test these scenarios at 375px width and at 1200px width:

| Scenario | Mobile (375px) | Desktop (1200px) |
|---|---|---|
| Not logged in — Query | Core only, no scope selector | Core only, no scope selector |
| Not logged in — Library | Core papers as cards | Core papers as table, no delete |
| Not logged in — /projects | Redirects to login | Redirects to login |
| Not logged in — /upload | Redirects to login | Redirects to login |
| Logged in — Query | Scope chips (no +New, no x), search | Full scope selector |
| Logged in — Library | Cards, no delete/members | Table with delete, members |
| Logged in — Projects | Graph + panel stacked, view-only | Graph + panel side-by-side, full management |
| Admin — Upload tab | Hidden | Visible |
| Admin — Admin tab | Hidden | Visible |

- [ ] **Step 5: Commit any fixes**

```bash
git add -u
git commit -m "fix: mobile responsive cleanup"
```
