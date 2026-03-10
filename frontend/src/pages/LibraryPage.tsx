import PaperList from "../components/PaperList";
import { useProject } from "../contexts/ProjectContext";
import { useAuth } from "../contexts/AuthContext";
import ScopeSelector from "../components/ScopeSelector";

export default function LibraryPage() {
  const { scope } = useProject();
  const { user } = useAuth();

  const effectiveScope = user ? scope : "core";

  return (
    <div>
      {user && <ScopeSelector />}
      <PaperList scope={effectiveScope} isAdmin={!!user?.is_admin} />
    </div>
  );
}
