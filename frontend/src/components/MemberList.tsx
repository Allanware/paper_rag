import { useState, useEffect } from "react";
import { listMembers, addMember, removeMember, transferCreator } from "../api";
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

type TransferMode = "step_down" | "admin_kick";

export default function MemberList({ project, onClose }: Props) {
  const { user } = useAuth();
  const [members, setMembers] = useState<Member[]>([]);
  const [newUsername, setNewUsername] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [transferPicker, setTransferPicker] = useState<{
    mode: TransferMode;
    creatorId: number;
    candidates: Member[];
  } | null>(null);
  const [selectedNewCreator, setSelectedNewCreator] = useState<number | null>(null);

  const iAmCreator = user && members.some(m => m.id === user.id && m.is_creator);
  const isCreatorOrAdmin = user && (user.is_admin || iAmCreator);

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

  const handleRemove = async (userId: number, isCreator: boolean) => {
    if (isCreator) {
      const candidates = members.filter(m => m.id !== userId);
      if (candidates.length === 0) {
        if (!confirm("No other members. This will delete the project. Continue?")) return;
        try {
          const result = await removeMember(project, userId);
          if (result.project_deleted) { onClose(); return; }
          loadMembers();
        } catch (err: any) {
          setError(err.response?.data?.detail || "Failed to remove member");
        }
        return;
      }
      setTransferPicker({ mode: "admin_kick", creatorId: userId, candidates });
      setSelectedNewCreator(candidates[0].id);
      return;
    }
    try {
      await removeMember(project, userId);
      loadMembers();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to remove member");
    }
  };

  const handleStepDown = () => {
    if (!user) return;
    const candidates = members.filter(m => m.id !== user.id);
    if (candidates.length === 0) return; // shouldn't happen — UI won't show button
    setTransferPicker({ mode: "step_down", creatorId: user.id, candidates });
    setSelectedNewCreator(candidates[0].id);
  };

  const confirmTransfer = async () => {
    if (!transferPicker || selectedNewCreator == null) return;
    setError("");
    try {
      if (transferPicker.mode === "step_down") {
        const result = await transferCreator(project, selectedNewCreator);
        if (result.caller_removed) { onClose(); return; }
        loadMembers();
      } else {
        const result = await removeMember(project, transferPicker.creatorId, selectedNewCreator);
        if (result.project_deleted) { onClose(); return; }
        loadMembers();
      }
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to transfer creator");
    }
    setTransferPicker(null);
    setSelectedNewCreator(null);
  };

  if (loading) return null;

  const otherMembers = members.filter(m => !m.is_creator);

  return (
    <div className="member-panel">
      <div className="member-panel-header">
        <h3>Members of {project}</h3>
        <button className="member-close" onClick={onClose}>&times;</button>
      </div>
      {error && <div className="status-banner error">{error}</div>}

      {transferPicker && (
        <div className="creator-transfer">
          <p>{transferPicker.mode === "step_down"
            ? "Choose who to transfer creator role to:"
            : "Choose the new creator:"}</p>
          <select
            value={selectedNewCreator ?? ""}
            onChange={e => setSelectedNewCreator(Number(e.target.value))}
          >
            {transferPicker.candidates.map(m => (
              <option key={m.id} value={m.id}>{m.username}</option>
            ))}
          </select>
          <div className="creator-transfer-actions">
            <button onClick={confirmTransfer}>Confirm</button>
            <button onClick={() => { setTransferPicker(null); setSelectedNewCreator(null); }}>Cancel</button>
          </div>
        </div>
      )}

      <ul className="member-list">
        {members.map(m => (
          <li key={m.id} className="member-item">
            <span>{m.username}</span>
            {m.is_creator && <span className="member-role">creator</span>}
            {m.is_admin && <span className="admin-badge">admin</span>}
            {isCreatorOrAdmin && !m.is_creator && (
              <button className="member-remove" onClick={() => handleRemove(m.id, false)}>&times;</button>
            )}
            {user?.is_admin && m.is_creator && m.id !== user.id && (
              <button className="member-remove" onClick={() => handleRemove(m.id, true)}>&times;</button>
            )}
          </li>
        ))}
      </ul>

      {iAmCreator && otherMembers.length > 0 && (
        <button className="step-down-btn" onClick={handleStepDown}>
          Transfer &amp; Leave
        </button>
      )}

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
