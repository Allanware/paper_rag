import { useState } from "react";
import type { Reference } from "../api";

export default function CitationCard({ reference }: { reference: Reference }) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className="citation-card">
      <div className="citation-card-header" onClick={() => setExpanded(!expanded)}>
        <span className="citation-card-key">[{reference.citation_key}]</span>
        <span className="citation-card-toggle">{expanded ? "\u25B2" : "\u25BC"}</span>
      </div>
      {expanded && (
        <div className="citation-card-body">
          <p><strong>Paper:</strong> {reference.title}</p>
          <p><strong>Section:</strong> {reference.section}</p>
          <p><strong>Summary:</strong> {reference.summary}</p>
          <p><strong>Relevance:</strong> {reference.relevance_score.toFixed(2)}</p>
        </div>
      )}
    </div>
  );
}
