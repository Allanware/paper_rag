# Mobile-Responsive UI Design

**Date:** 2026-03-10
**Approach:** CSS media queries + `useIsMobile()` hook

## Goal

Make the frontend usable on phones. Mobile is read-only (query + browse). All write/management actions remain desktop-only.

## Access Control (both desktop and mobile)

| User state | Query | Library | Projects | Upload | Admin |
|---|---|---|---|---|---|
| Not logged in | Core only | Core papers (read-only) | Hidden | Hidden | Hidden |
| Logged in | Core + projects | Core + project papers | View + manage | Yes | If admin |

**Desktop change needed:** Library route currently requires login. Change it to allow non-logged-in users (showing core papers only, no scope selector, no delete buttons).

## Mobile Breakpoint

`@media (max-width: 768px)` — single breakpoint. No tablet-specific styles.

## `useIsMobile()` Hook

A small React hook that returns `true` when `window.innerWidth <= 768`. Uses `matchMedia` listener for live updates. Components use this to conditionally hide management UI.

```typescript
// frontend/src/hooks/useIsMobile.ts
function useIsMobile(breakpoint = 768): boolean
```

## Navigation (mobile)

- **Logged in:** 3 equal-width tabs — Query | Library | Projects
- **Not logged in:** 2 tabs — Query | Library
- Upload and Admin tabs hidden entirely on mobile
- Compact user bar above tabs: username + logout (or "Log in" link)
- CSS handles: flex layout for tabs, hide `.user-header` details, smaller font

## Page Designs (mobile)

### Query Page

Minimal changes — already mostly single-column.

- Search input: full-width, `font-size: 16px` (prevents iOS auto-zoom)
- Search button: full-width below input
- Scope chips: wrap naturally (already `flex-wrap: wrap`)
- On mobile, scope selector hides the "+ New" button and chip delete "x" (read-only)
- Answer block: readable as-is, just ensure no horizontal overflow

### Library Page

Paper table → stacked card layout on mobile.

- Each paper renders as a card: **title** on first line, **authors · year** on second line
- No Journal column, no delete buttons, no Members button
- Section headers remain (with counts) but no Members expand button
- Sort: keep default (year desc). No sort toggle UI on mobile — too small for column headers
- Non-logged-in users: show core papers only, no scope selector

**Implementation:** `useIsMobile()` in `PaperList.tsx` to render card layout vs table. Or CSS-only: hide table, show cards via `display: none` / `display: block` at breakpoint.

### Projects Page

Graph + detail panel stacked vertically.

- `.projects-layout`: `flex-direction: column` on mobile
- Graph: full-width, SVG viewBox scales naturally
- Detail panel: full-width below graph, stacked instead of side-by-side
- **View-only on mobile:** hide via `useIsMobile()`:
  - "+ New project" button
  - Project create form
  - Member add UI (select + Add button)
  - Member remove buttons (×)
  - Transfer & Leave button
  - Delete project button
  - Creator transfer picker
- Color swatches remain (harmless, visual only)
- Node tapping works (click handlers already exist)

## ScopeSelector (mobile)

- Hide "+ New" chip button
- Hide chip delete "x" on each project chip
- Chips are tap-to-select only (read-only scope switching)

## CSS Changes (index.css)

Add a `@media (max-width: 768px)` block at the end of `index.css`:

### Navigation
- `.app-nav`: stack user bar above, tabs below
- Hide Upload/Admin links
- Equal-width tabs via `flex: 1`

### Shell
- `.app-shell`: reduce padding to `1rem` on mobile

### Paper table → cards
- `.paper-table`: `display: none` on mobile
- New `.paper-card` class (or reuse existing markup with CSS transforms)
- Alternatively: component-level switch via `useIsMobile()`

### Projects layout
- `.projects-layout`: `flex-direction: column`
- `.project-detail-panel`: `width: 100%` (remove fixed 240px)
- Hide `.projects-header .btn-primary` (new project button)

### Buttons & tap targets
- `.btn`, `.chip`: minimum height 44px on mobile
- `.btn-danger`, `.members-btn`, small action buttons: hidden on mobile

### Forms
- All text inputs: `font-size: 16px` minimum (prevents iOS zoom)

## Files to Modify

1. **`frontend/src/hooks/useIsMobile.ts`** — new file, ~15 lines
2. **`frontend/src/index.css`** — add `@media` block at end (~100-150 lines)
3. **`frontend/src/App.tsx`** — use `useIsMobile()` to hide Upload/Admin nav links
4. **`frontend/src/components/ScopeSelector.tsx`** — hide create/delete UI on mobile
5. **`frontend/src/components/PaperList.tsx`** — card layout on mobile
6. **`frontend/src/components/ProjectDetailPanel.tsx`** — hide management UI on mobile
7. **`frontend/src/pages/ProjectsPage.tsx`** — hide create project form on mobile
8. **`frontend/src/pages/LibraryPage.tsx`** — allow non-logged-in access (show core papers)
9. **`frontend/src/App.tsx`** — change Library route to not require login

## Out of Scope

- Tablet-specific layouts
- PWA / service worker
- Touch gestures (pinch-to-zoom on graph)
- Offline support
- Dark mode
