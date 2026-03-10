import { useState, useEffect, useMemo } from "react";
import { useLocation } from "react-router-dom";
import Markdown from "react-markdown";
import rehypeRaw from "rehype-raw";
import { listPapers, deletePaper, type PaperInfo } from "../api";
import MemberList from "./MemberList";

type SortKey = "paper_title" | "paper_year";
type SortDir = "asc" | "desc";

function sortPapers(papers: PaperInfo[], key: SortKey, dir: SortDir) {
  const copy = [...papers];
  copy.sort((a, b) => {
    const cmp = key === "paper_year"
      ? a.paper_year - b.paper_year
      : a.paper_title.localeCompare(b.paper_title);
    return dir === "asc" ? cmp : -cmp;
  });
  return copy;
}

function PaperTable({
  papers,
  sortKey,
  sortDir,
  toggleSort,
  onDelete,
  showDelete = true,
}: {
  papers: PaperInfo[];
  sortKey: SortKey;
  sortDir: SortDir;
  toggleSort: (key: SortKey) => void;
  onDelete: (id: string) => void;
  showDelete?: boolean;
}) {
  const arrow = (key: SortKey) =>
    sortKey === key ? (sortDir === "asc" ? " ▲" : " ▼") : "";

  return (
    <table className="paper-table">
      <thead>
        <tr>
          <th className="sortable" onClick={() => toggleSort("paper_title")}>
            Title{arrow("paper_title")}
          </th>
          <th>Authors</th>
          <th>Journal</th>
          <th className="sortable" onClick={() => toggleSort("paper_year")} style={{ whiteSpace: "nowrap" }}>
            Year{arrow("paper_year")}
          </th>
          {showDelete && <th></th>}
        </tr>
      </thead>
      <tbody>
        {papers.map((p) => (
          <tr key={p.paper_id}>
            <td>
              <Markdown rehypePlugins={[rehypeRaw]} components={{ p: ({ children }) => <>{children}</> }}>
                {p.paper_title}
              </Markdown>
            </td>
            <td className="col-authors">{p.paper_authors}</td>
            <td className="col-journal">{p.paper_journal}</td>
            <td className="col-year">{p.paper_year}</td>
            {showDelete && (
              <td>
                <button className="btn-danger" onClick={() => onDelete(p.paper_id)}>Delete</button>
              </td>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function PaperList({ scope }: { scope: string }) {
  const [papers, setPapers] = useState<PaperInfo[]>([]);
  const [sortKey, setSortKey] = useState<SortKey>("paper_year");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [membersProject, setMembersProject] = useState<string | null>(null);
  const location = useLocation();

  const load = () => {
    const opts =
      scope === "all" ? {} :
      scope === "core" ? { scope: "core" } :
      { project: scope };
    listPapers(opts).then(setPapers);
  };

  useEffect(() => { load(); }, [scope, location.key]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir(d => d === "asc" ? "desc" : "asc");
    } else {
      setSortKey(key);
      setSortDir(key === "paper_year" ? "desc" : "asc");
    }
  };

  const handleDelete = async (paperId: string) => {
    if (!confirm("Delete this paper and all its chunks?")) return;
    await deletePaper(paperId);
    load();
  };

  // Group papers by their group field, ordered by section priority
  const sections = useMemo(() => {
    const groups = new Map<string, PaperInfo[]>();
    for (const p of papers) {
      const g = p.group || "Core Library";
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g)!.push(p);
    }

    // Determine section order based on scope
    const ordered: { name: string; papers: PaperInfo[] }[] = [];

    if (scope !== "all" && scope !== "core") {
      // Project view: project papers first, then Core Library
      const projectPapers = groups.get(scope);
      if (projectPapers) {
        ordered.push({ name: scope, papers: sortPapers(projectPapers, sortKey, sortDir) });
        groups.delete(scope);
      }
    }

    // Core Library next (or first for "all"/"core" views)
    const corePapers = groups.get("Core Library");
    if (corePapers) {
      ordered.push({ name: "Core Library", papers: sortPapers(corePapers, sortKey, sortDir) });
      groups.delete("Core Library");
    }

    // Remaining project groups (for "all" view)
    for (const [name, groupPapers] of groups) {
      ordered.push({ name, papers: sortPapers(groupPapers, sortKey, sortDir) });
    }

    return ordered;
  }, [papers, sortKey, sortDir, scope]);

  if (papers.length === 0) return <p className="empty-state">No papers found.</p>;

  // Delete rules:
  // - "all" view: no delete buttons
  // - "core" view: delete on core papers
  // - project view: delete only on project-level papers (not core section)
  const canDelete = (sectionName: string) => {
    if (scope === "all") return false;
    if (scope === "core") return true;
    // Project view: only the project's own section
    return sectionName === scope;
  };

  // Single section in core view: no headers needed
  if (sections.length === 1 && scope === "core") {
    return (
      <PaperTable
        papers={sections[0].papers}
        sortKey={sortKey}
        sortDir={sortDir}
        toggleSort={toggleSort}
        onDelete={handleDelete}
        showDelete={canDelete(sections[0].name)}
      />
    );
  }

  // Multiple sections: render with headers
  return (
    <div>
      {sections.map((section) => (
        <div key={section.name} style={{ marginBottom: "2rem" }}>
          <h3 className="section-header">
            {section.name}
            <span className="count">
              ({section.papers.length})
            </span>
            {section.name !== "Core Library" && (
              <button className="members-btn" onClick={() =>
                setMembersProject(membersProject === section.name ? null : section.name)
              }>
                Members
              </button>
            )}
          </h3>
          {membersProject === section.name && (
            <MemberList project={section.name} onClose={() => setMembersProject(null)} />
          )}
          <PaperTable
            papers={section.papers}
            sortKey={sortKey}
            sortDir={sortDir}
            toggleSort={toggleSort}
            onDelete={handleDelete}
            showDelete={canDelete(section.name)}
          />
        </div>
      ))}
    </div>
  );
}
