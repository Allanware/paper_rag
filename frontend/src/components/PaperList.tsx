import { useState, useEffect, useMemo } from "react";
import Markdown from "react-markdown";
import rehypeRaw from "rehype-raw";
import { listPapers, deletePaper, type PaperInfo } from "../api";

type SortKey = "paper_title" | "paper_year";
type SortDir = "asc" | "desc";

export default function PaperList({ scope }: { scope: string }) {
  const [papers, setPapers] = useState<PaperInfo[]>([]);
  const [sortKey, setSortKey] = useState<SortKey>("paper_year");
  const [sortDir, setSortDir] = useState<SortDir>("desc");

  const load = () => {
    const opts =
      scope === "all" ? {} :
      scope === "core" ? { scope: "core" } :
      { project: scope };
    listPapers(opts).then(setPapers);
  };

  useEffect(() => { load(); }, [scope]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir(d => d === "asc" ? "desc" : "asc");
    } else {
      setSortKey(key);
      setSortDir(key === "paper_year" ? "desc" : "asc");
    }
  };

  const sorted = useMemo(() => {
    const copy = [...papers];
    copy.sort((a, b) => {
      let cmp: number;
      if (sortKey === "paper_year") {
        cmp = a.paper_year - b.paper_year;
      } else {
        cmp = a.paper_title.localeCompare(b.paper_title);
      }
      return sortDir === "asc" ? cmp : -cmp;
    });
    return copy;
  }, [papers, sortKey, sortDir]);

  const handleDelete = async (paperId: string) => {
    if (!confirm("Delete this paper and all its chunks?")) return;
    await deletePaper(paperId);
    load();
  };

  const arrow = (key: SortKey) =>
    sortKey === key ? (sortDir === "asc" ? " ▲" : " ▼") : "";

  if (papers.length === 0) return <p>No papers found.</p>;

  return (
    <table style={{ width: "100%", borderCollapse: "collapse" }}>
      <thead>
        <tr style={{ borderBottom: "2px solid #ddd", textAlign: "left" }}>
          <th style={{ padding: "0.5rem", cursor: "pointer", userSelect: "none" }} onClick={() => toggleSort("paper_title")}>
            Title{arrow("paper_title")}
          </th>
          <th style={{ padding: "0.5rem" }}>Authors</th>
          <th style={{ padding: "0.5rem" }}>Journal</th>
          <th style={{ padding: "0.5rem", cursor: "pointer", userSelect: "none" }} onClick={() => toggleSort("paper_year")}>
            Year{arrow("paper_year")}
          </th>
          <th style={{ padding: "0.5rem" }}>Chunks</th>
          <th style={{ padding: "0.5rem" }}></th>
        </tr>
      </thead>
      <tbody>
        {sorted.map((p) => (
          <tr key={p.paper_id} style={{ borderBottom: "1px solid #eee" }}>
            <td style={{ padding: "0.5rem" }}>
              <Markdown rehypePlugins={[rehypeRaw]} components={{ p: ({ children }) => <>{children}</> }}>
                {p.paper_title}
              </Markdown>
            </td>
            <td style={{ padding: "0.5rem" }}>{p.paper_authors}</td>
            <td style={{ padding: "0.5rem", fontSize: "0.9em", color: "#555" }}>{p.paper_journal}</td>
            <td style={{ padding: "0.5rem" }}>{p.paper_year}</td>
            <td style={{ padding: "0.5rem" }}>{p.chunk_count}</td>
            <td style={{ padding: "0.5rem" }}>
              <button onClick={() => handleDelete(p.paper_id)} style={{ color: "red", background: "none", border: "none", cursor: "pointer" }}>Delete</button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
