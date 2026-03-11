import { useEffect, useState } from "react";
import { useAuth } from "../contexts/AuthContext";
import { listUsers, deleteUser, createInvite, listInvites, revokeInvite } from "../api";

interface User {
  id: number;
  username: string;
  is_admin: boolean;
  created_at: string;
}

interface InviteCode {
  id: number;
  code: string;
  created_by: string;
  created_at: string;
  used_by: string | null;
  used_at: string | null;
}

export default function AdminPage() {
  const { user } = useAuth();
  const [users, setUsers] = useState<User[]>([]);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [error, setError] = useState("");

  const [invites, setInvites] = useState<InviteCode[]>([]);
  const [newCode, setNewCode] = useState<string | null>(null);
  const [inviteLoading, setInviteLoading] = useState(false);

  const loadUsers = () => {
    listUsers().then(setUsers).catch(() => setError("Failed to load users"));
  };

  const loadInvites = () => {
    listInvites().then(setInvites).catch(() => {});
  };

  useEffect(() => {
    loadUsers();
    loadInvites();
  }, []);

  const handleDelete = async (userId: number) => {
    setError("");
    try {
      await deleteUser(userId);
      setConfirmId(null);
      loadUsers();
    } catch (e: any) {
      setError(e.response?.data?.detail || "Failed to delete user");
    }
  };

  const handleGenerateInvite = async () => {
    setInviteLoading(true);
    setNewCode(null);
    try {
      const result = await createInvite();
      setNewCode(result.code);
      loadInvites();
    } catch (e: any) {
      setError(e.response?.data?.detail || "Failed to generate invite code");
    } finally {
      setInviteLoading(false);
    }
  };

  const handleRevoke = async (code: string) => {
    try {
      await revokeInvite(code);
      loadInvites();
    } catch (e: any) {
      setError(e.response?.data?.detail || "Failed to revoke invite code");
    }
  };

  return (
    <div>
      <h2 className="page-title">User Management</h2>
      {error && <div className="error-message">{error}</div>}
      <table className="admin-table">
        <thead>
          <tr>
            <th>Username</th>
            <th>Role</th>
            <th>Registered</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {users.map((u) => (
            <tr key={u.id}>
              <td>{u.username}</td>
              <td>
                {u.is_admin ? (
                  <span className="admin-badge">admin</span>
                ) : (
                  "member"
                )}
              </td>
              <td className="admin-date">
                {new Date(u.created_at).toLocaleDateString()}
              </td>
              <td>
                {!u.is_admin && u.id !== user?.id && (
                  confirmId === u.id ? (
                    <span className="admin-confirm">
                      <button className="btn-confirm-delete" onClick={() => handleDelete(u.id)}>Confirm</button>
                      <button className="btn-cancel-delete" onClick={() => setConfirmId(null)}>Cancel</button>
                    </span>
                  ) : (
                    <button className="btn-danger" onClick={() => setConfirmId(u.id)}>Delete</button>
                  )
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2 className="page-title" style={{ marginTop: "2rem" }}>Invite Codes</h2>
      <div style={{ marginBottom: "1rem", display: "flex", gap: "1rem", alignItems: "center" }}>
        <button onClick={handleGenerateInvite} disabled={inviteLoading}>
          {inviteLoading ? "Generating..." : "Generate Invite Code"}
        </button>
        {newCode && (
          <span style={{ fontFamily: "monospace", fontSize: "1.1rem", padding: "0.3rem 0.6rem", background: "var(--bg-secondary, #f0f0f0)", borderRadius: "4px" }}>
            {newCode}
          </span>
        )}
      </div>
      <table className="admin-table">
        <thead>
          <tr>
            <th>Code</th>
            <th>Created by</th>
            <th>Created</th>
            <th>Status</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {invites.map((inv) => (
            <tr key={inv.id}>
              <td style={{ fontFamily: "monospace" }}>{inv.code}</td>
              <td>{inv.created_by}</td>
              <td className="admin-date">{new Date(inv.created_at).toLocaleDateString()}</td>
              <td>
                {inv.used_by ? (
                  <span style={{ color: "var(--text-muted, #888)" }}>Used by {inv.used_by}</span>
                ) : (
                  <span style={{ color: "var(--accent, #4a9)" }}>Available</span>
                )}
              </td>
              <td>
                {!inv.used_by && (
                  <button className="btn-danger" onClick={() => handleRevoke(inv.code)}>Revoke</button>
                )}
              </td>
            </tr>
          ))}
          {invites.length === 0 && (
            <tr><td colSpan={5} style={{ textAlign: "center", color: "var(--text-muted, #888)" }}>No invite codes yet</td></tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
