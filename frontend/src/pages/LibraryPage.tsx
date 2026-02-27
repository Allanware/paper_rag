import PaperList from "../components/PaperList";
import { useProject } from "../contexts/ProjectContext";
import ScopeSelector from "../components/ScopeSelector";

export default function LibraryPage() {
  const { scope } = useProject();

  const label =
    scope === "all" ? "All Papers" :
    scope === "core" ? "Core Library" :
    `Project: ${scope}`;

  return (
    <div>
      <h1 className="page-title">{label}</h1>
      <ScopeSelector />
      <PaperList scope={scope} />
    </div>
  );
}
