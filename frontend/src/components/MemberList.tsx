import { useState, useEffect } from "react";
import { listMembers, addMember, removeMember } from "../api";
import { useAuth } from "../contexts/AuthContext";

interface Member {
  id: number;
  username: string;
  is_admin: boolean;
  is_creator: boolean;
  added_at: string;
}

interface Props {
  project: string;
  onClose: () => void;
}

export default function MemberList({ project, onClose }: Props) {
  const { user } = useAuth();
  const [members, setMembers] = useState<Member[]>([]);
  const [newUsername, setNewUsername] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const isCreatorOrAdmin = user && (
    user.is_admin || members.some(m => m.id === user.id && m.is_creator)
  );

  useEffect(() => { loadMembers(); }, [project]);

  const loadMembers = async () => {
    try {
      const data = await listMembers(project);
      setMembers(data);
    } catch { setError("Failed to load members"); }
    finally { setLoading(false); }
  };

  const handleAdd = async () => {
    if (!newUsername.trim()) return;
    setError("");
    try {
      await addMember(project, newUsername.trim());
      setNewUsername("");
      loadMembers();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to add member");
    }
  };

  const handleRemove = async (userId: number) => {
    try {
      await removeMember(project, userId);
      loadMembers();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to remove member");
    }
  };

  if (loading) return null;

  return (
    <div className="member-panel">
      <div className="member-panel-header">
        <h3>Members of {project}</h3>
        <button className="member-close" onClick={onClose}>&times;</button>
      </div>
      {error && <div className="status-banner error">{error}</div>}
      <ul className="member-list">
        {members.map(m => (
          <li key={m.id} className="member-item">
            <span>{m.username}</span>
            {m.is_creator && <span className="member-role">creator</span>}
            {m.is_admin && <span className="admin-badge">admin</span>}
            {isCreatorOrAdmin && !m.is_creator && (
              <button className="member-remove" onClick={() => handleRemove(m.id)}>&times;</button>
            )}
          </li>
        ))}
      </ul>
      {isCreatorOrAdmin && (
        <div className="member-add">
          <input
            type="text"
            placeholder="Username to add"
            value={newUsername}
            onChange={e => setNewUsername(e.target.value)}
            onKeyDown={e => e.key === "Enter" && handleAdd()}
          />
          <button onClick={handleAdd}>Add</button>
        </div>
      )}
    </div>
  );
}
