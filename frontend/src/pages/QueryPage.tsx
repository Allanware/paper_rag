import { useState, useEffect } from "react";
import Markdown from "react-markdown";
import rehypeRaw from "rehype-raw";
import remarkGfm from "remark-gfm";
import { query, type QueryResult } from "../api";
import { useProject } from "../contexts/ProjectContext";
import { useAuth } from "../contexts/AuthContext";
import ScopeSelector from "../components/ScopeSelector";

const RECENT_QUERIES_KEY = "recentQueries";
const MAX_RECENT = 5;

/**
 * Convert [Author et al., Year] inline citations to numbered footnotes
 * with clickable links that scroll to the corresponding reference.
 */
function convertToFootnotes(answer: string): string {
  // Find the References/Bibliography section heading
  const refsHeadingRe =
    /\n\s*(?:#{1,3}\s*)?(?:\*\*)?(?:References|Bibliography)(?:\*\*)?:?\s*\n/i;
  const refsMatch = refsHeadingRe.exec(answer);
  if (!refsMatch || refsMatch.index === undefined) return answer;

  const body = answer.slice(0, refsMatch.index);
  const refsText = answer.slice(refsMatch.index + refsMatch[0].length);

  // Match [text containing a 4-digit year], but not markdown links [text](url)
  const citationRe = /\[([^\]]*?\d{4}[a-z]?)\](?!\()/g;

  // First pass: collect unique citation keys in order of first appearance
  const citationOrder: string[] = [];
  const citationMap = new Map<string, number>();
  let m;
  while ((m = citationRe.exec(body)) !== null) {
    // Handle compound citations like [Smith et al., 2020; Jones et al., 2019]
    const parts = m[1].split(/;\s*/);
    for (const part of parts) {
      const key = part.trim();
      if (key && !citationMap.has(key)) {
        citationMap.set(key, citationOrder.length + 1);
        citationOrder.push(key);
      }
    }
  }

  if (citationOrder.length === 0) return answer;

  // Second pass: replace [Author, Year] with superscript [N] links
  let newBody = body.replace(citationRe, (_full, content: string) => {
    const parts = content.split(/;\s*/);
    const links = parts.map((p) => {
      const key = p.trim();
      const num = citationMap.get(key);
      return num
        ? `<a href="#ref-${num}" class="footnote-link">${num}</a>`
        : key;
    });
    return `<sup>[${links.join(", ")}]</sup>`;
  });

  // Merge adjacent footnotes: <sup>[1]</sup><sup>[2]</sup> → <sup>[1, 2]</sup>
  newBody = newBody.replace(/\]<\/sup>\s*<sup>\[/g, ", ");

  // Parse original reference lines
  const refLines = refsText.split("\n").filter((l) => l.trim());

  // Rebuild references with numbered anchors
  const numberedRefs = citationOrder.map((citKey, i) => {
    const num = i + 1;
    const refLine = refLines.find((l) => l.includes(citKey));
    let content = refLine
      ? refLine.replace(/^\s*[-*•]\s*/, "").replace(/^\d+\.\s*/, "")
      : citKey;
    // Convert markdown **bold** and *italic* to HTML (needed inside <div>)
    content = content.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    content = content.replace(/\*([^*]+)\*/g, "<em>$1</em>");
    // Style relevance scores
    content = content.replace(
      /\(relevance:\s*([\d.]+)\)/,
      '<span class="relevance-score">(relevance: $1)</span>'
    );
    return `<div id="ref-${num}" class="footnote-ref"><span class="footnote-num">[${num}]</span> ${content}</div>`;
  });

  return (
    newBody +
    '\n\n<div class="footnote-section"><h2>References</h2>' +
    numberedRefs.join("\n") +
    "</div>"
  );
}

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
  const { user } = useAuth();
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [recentQueries, setRecentQueries] = useState<string[]>([]);
  const [showRecent, setShowRecent] = useState(false);

  // Map scope to query API params:
  // "core" → core_only (only core papers)
  // project → project filter (core + project papers)
  // When not logged in, force core_only
  const queryOpts = !user || scope === "core"
    ? { core_only: true }
    : { project: scope };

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
      {user && <ScopeSelector />}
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
          <button type="submit" disabled={loading} className="btn btn-primary search-btn">
            {loading ? "..." : "Go"}
          </button>
        </div>
      </form>

      {loading && (
        <div className="loading-indicator">
          <div className="loading-spinner" />
          <span className="loading-text">Searching papers and generating answer…</span>
        </div>
      )}

      {error && <p className="error-message">{error}</p>}

      {result && !loading && (
        <div className="answer-block">
          <Markdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeRaw]}>{convertToFootnotes(result.answer)}</Markdown>
        </div>
      )}
    </div>
  );
}
