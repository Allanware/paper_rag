import { useState } from "react";
import { NODE_COLORS, DEFAULT_NODE_COLOR, type NodeColor } from "./projectColors";

interface Member {
  id: number;
  username: string;
  is_admin: boolean;
  is_creator: boolean;
}

interface UserInfo {
  id: number;
  username: string;
}

interface ProjectWithMembers {
  name: string;
  description: string;
  created_date: string;
  members: Member[];
  isCreator: boolean;
}

interface Props {
  selectedNodeId: string;
  projects: ProjectWithMembers[];
  allUsers: UserInfo[];
  currentUserId: number;
  isAdmin: boolean;
  colorMap: Record<string, NodeColor>;
  onColorChange: (project: string, color: NodeColor) => void;
  onAddMember: (project: string, username: string) => Promise<void>;
  onRemoveMember: (project: string, userId: number, newCreatorId?: number) => Promise<void>;
  onTransferCreator: (project: string, newCreatorId: number) => Promise<void>;
  onDeleteProject: (name: string) => void;
  onClose: () => void;
  readOnly?: boolean;
}

export default function ProjectDetailPanel({
  selectedNodeId,
  projects,
  allUsers,
  currentUserId,
  isAdmin,
  colorMap,
  onColorChange,
  onAddMember,
  onRemoveMember,
  onTransferCreator,
  onDeleteProject,
  onClose,
  readOnly = false,
}: Props) {
  const [selectedUserId, setSelectedUserId] = useState<number | "">("");
  const [adding, setAdding] = useState(false);
  const [transferPicker, setTransferPicker] = useState<{ creatorId: number; candidates: Member[] } | null>(null);
  const [transferTarget, setTransferTarget] = useState<number | "">("");

  const colonIdx = selectedNodeId.indexOf(":");
  const type = selectedNodeId.slice(0, colonIdx);
  const entityId = selectedNodeId.slice(colonIdx + 1);

  if (type === "project") {
    const proj = projects.find((p) => p.name === entityId);
    if (!proj) return null;

    const canManage = isAdmin || proj.isCreator;
    const canDelete = isAdmin || proj.isCreator;
    const memberIds = new Set(proj.members.map((m) => m.id));
    const availableUsers = allUsers.filter(
      (u) => !memberIds.has(u.id) && u.username !== "admin"
    );
    const activeColor = colorMap[proj.name] ?? DEFAULT_NODE_COLOR;

    const handleAdd = async () => {
      if (selectedUserId === "") return;
      const u = allUsers.find((u) => u.id === selectedUserId);
      if (!u) return;
      setAdding(true);
      try {
        await onAddMember(proj.name, u.username);
        setSelectedUserId("");
      } finally {
        setAdding(false);
      }
    };

    return (
      <div className="project-detail-panel">
        <div className="detail-panel-header">
          <div className="detail-panel-title-row">
            <h3>{proj.name}</h3>
            <div className="detail-panel-swatches">
              {NODE_COLORS.map((c) => (
                <button
                  key={c.name}
                  className={`graph-palette-swatch ${c.name === activeColor.name ? "graph-palette-swatch--active" : ""}`}
                  style={{ background: c.fill }}
                  onClick={() => onColorChange(proj.name, c)}
                  title={c.name}
                />
              ))}
            </div>
          </div>
          <button className="member-close" onClick={onClose}>&#9662;</button>
        </div>
        {proj.description && (
          <p className="detail-panel-desc">{proj.description}</p>
        )}

        <h4 className="detail-panel-section">Members</h4>

        {!readOnly && transferPicker && (
          <div className="creator-transfer">
            <p>{proj.isCreator ? "Transfer creator role to:" : "Choose the new creator:"}</p>
            <select
              value={transferTarget}
              onChange={(e) => setTransferTarget(e.target.value ? Number(e.target.value) : "")}
            >
              <option value="">Select member...</option>
              {transferPicker.candidates.map((m) => (
                <option key={m.id} value={m.id}>{m.username}</option>
              ))}
            </select>
            <div className="creator-transfer-actions">
              <button
                disabled={transferTarget === ""}
                onClick={async () => {
                  if (transferTarget === "") return;
                  if (proj.isCreator) {
                    await onTransferCreator(proj.name, transferTarget);
                  } else {
                    await onRemoveMember(proj.name, transferPicker.creatorId, transferTarget);
                  }
                  setTransferPicker(null);
                  setTransferTarget("");
                }}
              >Confirm</button>
              <button onClick={() => { setTransferPicker(null); setTransferTarget(""); }}>Cancel</button>
            </div>
          </div>
        )}

        <ul className="member-list">
          {proj.members.map((m) => (
            <li key={m.id} className="member-item">
              <span className={`member-username${m.id === currentUserId ? " member-username--current" : ""}`}>{m.username}</span>
              {m.is_creator && <span className="member-role">creator</span>}
              {!readOnly && m.is_creator && proj.isCreator && m.id === currentUserId && proj.members.length > 1 && (
                <button
                  className="step-down-inline-btn"
                  onClick={() => {
                    const candidates = proj.members.filter((c) => c.id !== currentUserId);
                    setTransferPicker({ creatorId: currentUserId, candidates });
                  }}
                >
                  Transfer &amp; Leave
                </button>
              )}
              {m.is_admin && <span className="admin-badge">admin</span>}
              {!readOnly && canManage && !m.is_creator && (
                <button
                  className="member-remove"
                  onClick={() => onRemoveMember(proj.name, m.id)}
                >
                  &times;
                </button>
              )}
              {!readOnly && isAdmin && m.is_creator && m.id !== currentUserId && (
                <button
                  className="member-remove"
                  onClick={() => {
                    const candidates = proj.members.filter((c) => c.id !== m.id);
                    if (candidates.length === 0) {
                      if (confirm("No other members. This will delete the project. Continue?")) {
                        onRemoveMember(proj.name, m.id);
                      }
                    } else {
                      setTransferPicker({ creatorId: m.id, candidates });
                    }
                  }}
                >
                  &times;
                </button>
              )}
            </li>
          ))}
        </ul>


        {!readOnly && canManage && availableUsers.length > 0 && (
          <div className="member-add">
            <select
              value={selectedUserId}
              onChange={(e) =>
                setSelectedUserId(e.target.value ? Number(e.target.value) : "")
              }
            >
              <option value="">Add member...</option>
              {availableUsers.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.username}
                </option>
              ))}
            </select>
            <button onClick={handleAdd} disabled={selectedUserId === "" || adding}>
              Add
            </button>
          </div>
        )}

        {!readOnly && canDelete && (
          <button
            className="project-delete-btn detail-panel-delete"
            onClick={() => onDeleteProject(proj.name)}
          >
            Delete project
          </button>
        )}
      </div>
    );
  }

  // User node
  const userId = Number(entityId);
  const userInfo = allUsers.find((u) => u.id === userId);
  if (!userInfo) return null;

  const userProjects = projects.filter((p) =>
    p.members.some((m) => m.id === userId)
  );

  return (
    <div className="project-detail-panel">
      <div className="detail-panel-header">
        <h3>{userInfo.username}</h3>
        <button className="member-close" onClick={onClose}>&#9662;</button>
      </div>

      <h4 className="detail-panel-section">Projects</h4>
      {userProjects.length === 0 ? (
        <p className="projects-empty">No projects</p>
      ) : (
        <ul className="member-list">
          {userProjects.map((p) => {
            const membership = p.members.find((m) => m.id === userId);
            return (
              <li key={p.name} className="member-item">
                <span className="member-username">{p.name}</span>
                {membership?.is_creator && (
                  <span className="member-role">creator</span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
