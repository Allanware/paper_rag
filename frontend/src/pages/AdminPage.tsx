import { useEffect, useState } from "react";
import { useAuth } from "../contexts/AuthContext";
import { listUsers, deleteUser } from "../api";

interface User {
  id: number;
  username: string;
  is_admin: boolean;
  created_at: string;
}

export default function AdminPage() {
  const { user } = useAuth();
  const [users, setUsers] = useState<User[]>([]);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [error, setError] = useState("");

  const load = () => {
    listUsers().then(setUsers).catch(() => setError("Failed to load users"));
  };

  useEffect(load, []);

  const handleDelete = async (userId: number) => {
    setError("");
    try {
      await deleteUser(userId);
      setConfirmId(null);
      load();
    } catch (e: any) {
      setError(e.response?.data?.detail || "Failed to delete user");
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
    </div>
  );
}
