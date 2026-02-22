import { useState, useEffect } from "react";
import { listPapers, deletePaper, type PaperInfo } from "../api";

export default function PaperList({ project }: { project?: string }) {
  const [papers, setPapers] = useState<PaperInfo[]>([]);

  const load = () => listPapers(project).then(setPapers);

  useEffect(() => { load(); }, [project]);

  const handleDelete = async (paperId: string) => {
    if (!confirm("Delete this paper and all its chunks?")) return;
    await deletePaper(paperId);
    load();
  };

  if (papers.length === 0) return <p>No papers found.</p>;

  return (
    <table style={{ width: "100%", borderCollapse: "collapse" }}>
      <thead>
        <tr style={{ borderBottom: "2px solid #ddd", textAlign: "left" }}>
          <th style={{ padding: "0.5rem" }}>Title</th>
          <th style={{ padding: "0.5rem" }}>Authors</th>
          <th style={{ padding: "0.5rem" }}>Year</th>
          <th style={{ padding: "0.5rem" }}>Chunks</th>
          <th style={{ padding: "0.5rem" }}></th>
        </tr>
      </thead>
      <tbody>
        {papers.map((p) => (
          <tr key={p.paper_id} style={{ borderBottom: "1px solid #eee" }}>
            <td style={{ padding: "0.5rem" }}>{p.paper_title}</td>
            <td style={{ padding: "0.5rem" }}>{p.paper_authors}</td>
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
