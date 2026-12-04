import { Fragment, useEffect, useState } from "react";
import Markdown from "react-markdown";
import rehypeRaw from "rehype-raw";
import { listFigures, figureUrl, type Figure, type FigurePage } from "../api";

// Paper titles from the catalog can carry inline HTML/markdown (e.g. <i>in vivo</i>), as in PaperList
function Title({ text }: { text: string }) {
  return (
    <Markdown rehypePlugins={[rehypeRaw]} components={{ p: ({ children }) => <>{children}</> }}>
      {text}
    </Markdown>
  );
}

function paperLine(f: Figure) {
  return [f.paper_authors, f.paper_journal, f.paper_year || ""].filter(Boolean).join(" · ");
}

function FigureDetail({ fig, onClose }: { fig: Figure; onClose: () => void }) {
  const [rotation, setRotation] = useState(0);
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null);

  // CSS rotation doesn't change layout size, so at 90°/270° give the frame swapped
  // dimensions that fit the dialog and center the rotated image inside it.
  let frame: React.CSSProperties | undefined;
  let img: React.CSSProperties = { transform: `rotate(${rotation}deg)` };
  if (rotation % 180 !== 0 && natural) {
    const fitW = Math.min(900, window.innerWidth - 80);
    const fitH = window.innerHeight * 0.7;
    const h = Math.min(fitW, (fitH * natural.h) / natural.w); // image height = on-screen width
    const w = (h * natural.w) / natural.h;
    frame = { position: "relative", width: h, height: w };
    img = { ...img, position: "absolute", width: w, height: h, left: (h - w) / 2, top: (w - h) / 2, maxWidth: "none", maxHeight: "none" };
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="figure-modal-backdrop" onClick={onClose}>
      <div className="figure-modal" role="dialog" aria-modal="true" aria-label={fig.label} onClick={(e) => e.stopPropagation()}>
        <div className="figure-modal-toolbar">
          <strong>{fig.label}</strong>
          <span className="figure-modal-page">page {fig.page}</span>
          <button className="btn btn-secondary" onClick={() => setRotation((rotation + 90) % 360)}>Rotate</button>
          <button className="btn btn-ghost" onClick={onClose} aria-label="Close" autoFocus>✕</button>
        </div>
        <div className="figure-modal-image">
          <div style={frame}>
            <img
              src={figureUrl(fig.image)}
              alt={fig.caption || fig.label}
              style={img}
              onLoad={(e) => setNatural({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })}
            />
          </div>
        </div>
        <p className="figure-caption">{fig.caption}</p>
        <div className="figure-paper">
          <div className="figure-paper-title"><Title text={fig.paper_title} /></div>
          <div className="figure-paper-meta">
            {paperLine(fig)}
            {" · "}
            <a href={`https://doi.org/${fig.paper_id}`} target="_blank" rel="noreferrer">{fig.paper_id}</a>
          </div>
          {fig.section && <div className="figure-paper-meta">Section: {fig.section}</div>}
        </div>
        {fig.citing && (
          <div className="figure-citing">
            <h4>Cited in the text</h4>
            {fig.citing.split("\n\n").map((p, i) => <blockquote key={i}>{p}</blockquote>)}
          </div>
        )}
      </div>
    </div>
  );
}

export default function FiguresPage() {
  const [input, setInput] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<FigurePage | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<Figure | null>(null);

  useEffect(() => {
    let stale = false;
    setLoading(true);
    setError("");
    setData(null); // never show the previous results under the new query's heading
    listFigures(q, page)
      // a backend without the figures API answers with the SPA's index.html
      .then((d) => !stale && (Array.isArray(d?.items) ? setData(d) : setError("Figures are not available yet.")))
      .catch(() => !stale && setError("Could not load figures."))
      .finally(() => !stale && setLoading(false));
    return () => { stale = true; };
  }, [q, page]);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setQ(input.trim());
    setPage(1);
  };

  const items = data?.items ?? [];

  return (
    <div>
      <form onSubmit={submit} className="search-form">
        <div className="search-row">
          <div className="search-wrapper">
            <input
              type="search"
              className="search-input"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Search figures and tables, e.g. NAD(P)H lifetime in T cells"
              aria-label="Search figures"
              maxLength={300}
            />
          </div>
          <button type="submit" disabled={loading} className="btn btn-primary search-btn">
            {loading ? "..." : "Go"}
          </button>
        </div>
      </form>

      {loading && (
        <div className="loading-indicator">
          <div className="loading-spinner" />
          <span className="loading-text">{q ? "Searching figures…" : "Loading figures…"}</span>
        </div>
      )}
      {error && <p className="error-message">{error}</p>}
      {data && !error && (
        <p className="figure-count">
          {q ? `${data.total} best matches for “${q}”` : `${data.total} figures and tables`}
          {q && <button className="btn btn-ghost" onClick={() => { setInput(""); setQ(""); setPage(1); }}>Show all</button>}
        </p>
      )}
      {data && !loading && items.length === 0 && !error && <p className="figure-count">No figures found.</p>}

      <div className="figure-grid">
        {items.map((f, i) => (
          <Fragment key={f.image}>
            {!q && (i === 0 || items[i - 1].paper_id !== f.paper_id) && (
              <div className="figure-paper-heading">
                <div className="figure-paper-title"><Title text={f.paper_title} /></div>
                <div className="figure-paper-meta">{paperLine(f)}</div>
              </div>
            )}
            <button className="figure-tile" onClick={() => setOpen(f)}>
              <img src={figureUrl(f.thumb)} alt={f.label} loading="lazy" />
              <span className="figure-tile-label">{f.label}</span>
              <span className="figure-tile-caption">{f.caption.replace(/^\s*(supplementa\S*\s+)?\S+\s*S?\d+\s*[.:|]?\s*/i, "")}</span>
              {q && <span className="figure-tile-paper"><Title text={f.paper_title} /></span>}
            </button>
          </Fragment>
        ))}
      </div>

      {!q && data && data.pages > 1 && (
        <div className="figure-pager">
          <button className="btn btn-secondary" disabled={page <= 1 || loading} onClick={() => { setPage(page - 1); window.scrollTo(0, 0); }}>Previous</button>
          <span>Page {data.page} of {data.pages}</span>
          <button className="btn btn-secondary" disabled={page >= data.pages || loading} onClick={() => { setPage(page + 1); window.scrollTo(0, 0); }}>Next</button>
        </div>
      )}

      {open && <FigureDetail fig={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
