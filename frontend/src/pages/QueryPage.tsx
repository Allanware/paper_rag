import { useState, useEffect } from "react";
import Markdown from "react-markdown";
import { query, type QueryResult } from "../api";

const RECENT_QUERIES_KEY = "recentQueries";
const MAX_RECENT = 5;

function loadRecentQueries(): string[] {
  try {
    const raw = localStorage.getItem(RECENT_QUERIES_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

function saveRecentQuery(q: string) {
  const recent = loadRecentQueries().filter((r) => r !== q);
  recent.unshift(q);
  localStorage.setItem(RECENT_QUERIES_KEY, JSON.stringify(recent.slice(0, MAX_RECENT)));
}

export default function QueryPage() {
  const [question, setQuestion] = useState("");
  const [project, setProject] = useState("");
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [recentQueries, setRecentQueries] = useState<string[]>([]);
  const [showRecent, setShowRecent] = useState(false);

  useEffect(() => {
    setRecentQueries(loadRecentQueries());
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim()) return;
    setShowRecent(false);
    setLoading(true);
    setError("");
    try {
      const res = await query(question, project || undefined);
      setResult(res);
      saveRecentQuery(question.trim());
      setRecentQueries(loadRecentQueries());
    } catch (err: any) {
      setError(err.message || "Query failed");
    } finally {
      setLoading(false);
    }
  };

  const handleSelectRecent = (q: string) => {
    setQuestion(q);
    setShowRecent(false);
  };

  return (
    <div>
      <h1>Ask the Vault</h1>
      <form onSubmit={handleSubmit}>
        <div style={{ marginBottom: "0.5rem", position: "relative" }}>
          <input
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onFocus={() => setShowRecent(true)}
            onBlur={() => setTimeout(() => setShowRecent(false), 150)}
            placeholder="What is the fluorescence lifetime of free NADH?"
            style={{ width: "100%", padding: "0.5rem", fontSize: "1rem" }}
          />
          {showRecent && recentQueries.length > 0 && (
            <ul
              style={{
                position: "absolute",
                top: "100%",
                left: 0,
                right: 0,
                margin: 0,
                padding: 0,
                listStyle: "none",
                background: "#fff",
                border: "1px solid #ccc",
                borderTop: "none",
                borderRadius: "0 0 4px 4px",
                zIndex: 10,
                boxShadow: "0 2px 6px rgba(0,0,0,0.1)",
              }}
            >
              {recentQueries.map((q, i) => (
                <li
                  key={i}
                  onMouseDown={() => handleSelectRecent(q)}
                  style={{
                    padding: "0.5rem 0.75rem",
                    cursor: "pointer",
                    borderBottom: i < recentQueries.length - 1 ? "1px solid #eee" : "none",
                    fontSize: "0.9rem",
                    color: "#333",
                  }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = "#f5f5f5")}
                  onMouseLeave={(e) => (e.currentTarget.style.background = "#fff")}
                >
                  {q}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div style={{ display: "flex", gap: "0.5rem", marginBottom: "1rem" }}>
          <input
            type="text"
            value={project}
            onChange={(e) => setProject(e.target.value)}
            placeholder="Project filter (optional)"
            style={{ padding: "0.5rem" }}
          />
          <button type="submit" disabled={loading} style={{ padding: "0.5rem 1rem" }}>
            {loading ? "Searching..." : "Search"}
          </button>
        </div>
      </form>

      {error && <p style={{ color: "red" }}>{error}</p>}

      {result && (
        <div style={{ lineHeight: 1.6 }}>
          <Markdown>{result.answer}</Markdown>
        </div>
      )}
    </div>
  );
}
