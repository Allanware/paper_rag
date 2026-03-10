import PaperList from "../components/PaperList";
import { useProject } from "../contexts/ProjectContext";
import { useAuth } from "../contexts/AuthContext";
import ScopeSelector from "../components/ScopeSelector";

export default function LibraryPage() {
  const { scope } = useProject();
  const { user } = useAuth();

  const effectiveScope = user ? (scope === "all" ? "core" : scope) : "core";

  const label =
    effectiveScope === "core" ? "Core Library" :
    `Project: ${effectiveScope}`;

  return (
    <div>
      <h1 className="page-title">{label}</h1>
      {user && <ScopeSelector />}
      <PaperList scope={effectiveScope} isAdmin={!!user?.is_admin} />
    </div>
  );
}
