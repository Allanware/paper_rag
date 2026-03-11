import { useState, FormEvent } from "react";
import { useNavigate, Link } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    if (password !== confirm) {
      setError("Passwords do not match");
      return;
    }
    if (password.length < 6) {
      setError("Password must be at least 6 characters");
      return;
    }
    if (!inviteCode.trim()) {
      setError("Invite code is required");
      return;
    }
    setLoading(true);
    try {
      await register(username, password, inviteCode.trim());
      navigate("/");
    } catch (err: any) {
      setError(err.response?.data?.detail || "Registration failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-page">
      <form className="auth-form" onSubmit={handleSubmit}>
        <h2>Create account</h2>
        {error && <div className="status-banner error">{error}</div>}
        <label>
          Invite code
          <input type="text" value={inviteCode} onChange={e => setInviteCode(e.target.value)} required autoFocus placeholder="Enter your invite code" />
        </label>
        <label>
          Username
          <input type="text" value={username} onChange={e => setUsername(e.target.value)} required minLength={3} maxLength={32} pattern="^[a-zA-Z0-9_]+$" title="3-32 characters, letters, numbers, and underscores only" />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} required minLength={6} />
        </label>
        <label>
          Confirm password
          <input type="password" value={confirm} onChange={e => setConfirm(e.target.value)} required />
        </label>
        <button type="submit" disabled={loading}>{loading ? "Creating..." : "Create account"}</button>
        <p className="auth-link">Already have an account? <Link to="/login">Log in</Link></p>
      </form>
    </div>
  );
}
