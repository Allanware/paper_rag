import { useState } from "react";
import Markdown from "react-markdown";
import { query, type QueryResult, type Reference } from "../api";
import CitationCard from "../components/CitationCard";

export default function QueryPage() {
  const [question, setQuestion] = useState("");
  const [project, setProject] = useState("");
  const [result, setResult] = useState<QueryResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim()) return;
    setLoading(true);
    setError("");
    try {
      const res = await query(question, project || undefined);
      setResult(res);
    } catch (err: any) {
      setError(err.message || "Query failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div>
      <h1>Ask the Vault</h1>
      <form onSubmit={handleSubmit}>
        <div style={{ marginBottom: "0.5rem" }}>
          <input
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="What is the fluorescence lifetime of free NADH?"
            style={{ width: "100%", padding: "0.5rem", fontSize: "1rem" }}
          />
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
        <div>
          <div style={{ lineHeight: 1.6, marginBottom: "1.5rem" }}>
            <Markdown>{result.answer}</Markdown>
          </div>
          {result.references.length > 0 && (
            <div>
              <h3>Sources</h3>
              {result.references.map((ref: Reference, i: number) => (
                <CitationCard key={i} reference={ref} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
