import { useState } from "react";
import type { Reference } from "../api";

export default function CitationCard({ reference }: { reference: Reference }) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div style={{ border: "1px solid #ddd", borderRadius: "4px", padding: "0.75rem", marginBottom: "0.5rem" }}>
      <div
        onClick={() => setExpanded(!expanded)}
        style={{ cursor: "pointer", display: "flex", justifyContent: "space-between" }}
      >
        <strong>[{reference.citation_key}]</strong>
        <span style={{ color: "#666" }}>{expanded ? "\u25B2" : "\u25BC"}</span>
      </div>
      {expanded && (
        <div style={{ marginTop: "0.5rem", fontSize: "0.9rem", color: "#444" }}>
          <p><strong>Paper:</strong> {reference.title}</p>
          <p><strong>Section:</strong> {reference.section}</p>
          <p><strong>Summary:</strong> {reference.summary}</p>
          <p><strong>Relevance:</strong> {reference.relevance_score.toFixed(2)}</p>
        </div>
      )}
    </div>
  );
}
