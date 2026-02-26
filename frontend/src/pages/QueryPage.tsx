import { useState, useEffect } from "react";
import Markdown from "react-markdown";
import rehypeRaw from "rehype-raw";
import { query, type QueryResult } from "../api";
import { useProject } from "../contexts/ProjectContext";
import ScopeSelector from "../components/ScopeSelector";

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
  const { scope } = useProject();
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [recentQueries, setRecentQueries] = useState<string[]>([]);
  const [showRecent, setShowRecent] = useState(false);

  // Map scope to query API params:
  // "all" → no filter (search everything)
  // "core" → core_only (only core papers)
  // project → project filter (core + project papers)
  const queryOpts = scope === "core"
    ? { core_only: true }
    : scope !== "all"
      ? { project: scope }
      : undefined;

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
      const res = await query(question, queryOpts);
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
      <h1 className="page-title">Ask the Vault</h1>
      <ScopeSelector />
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
                <li
                  key={i}
                  onMouseDown={() => handleSelectRecent(q)}
                >
                  {q}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="search-actions">
          <button type="submit" disabled={loading} className="btn btn-primary">
            {loading ? "Searching..." : "Search"}
          </button>
        </div>
      </form>

      {error && <p className="error-message">{error}</p>}

      {result && (
        <div className="answer-block">
          <Markdown rehypePlugins={[rehypeRaw]}>{result.answer}</Markdown>
        </div>
      )}
    </div>
  );
}
