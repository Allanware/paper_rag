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
      <h2>{label}</h2>
      <ScopeSelector />
      <PaperList scope={scope} />
    </div>
  );
}
