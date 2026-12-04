import { BrowserRouter, Routes, Route, NavLink, Navigate } from "react-router-dom";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { ProjectProvider } from "./contexts/ProjectContext";
import useIsMobile from "./hooks/useIsMobile";
import QueryPage from "./pages/QueryPage";
import UploadPage from "./pages/UploadPage";
import LibraryPage from "./pages/LibraryPage";
import FiguresPage from "./pages/FiguresPage";
import ProjectsPage from "./pages/ProjectsPage";
import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";
import AdminPage from "./pages/AdminPage";

function Shell() {
  const { user, loading, logout } = useAuth();
  const isMobile = useIsMobile();

  // While validating a stored token, don't evaluate auth guards yet —
  // but still render public routes (query, library, login, register).
  const authed = !loading && !!user;

  return (
    <div className="app-shell">
      <nav className="app-nav">
        <NavLink to="/" end>Query</NavLink>
        <NavLink to="/library">Library</NavLink>
        <NavLink to="/figures">Figures</NavLink>
        {authed && !isMobile && <NavLink to="/upload">Upload</NavLink>}
        {authed && <NavLink to="/projects">Projects</NavLink>}
        {authed && user?.is_admin && !isMobile && <NavLink to="/admin">Admin</NavLink>}
        {authed ? (
          <div className="user-header">
            <span>{user.username}</span>
            {user.is_admin && <span className="admin-badge">admin</span>}
            <button onClick={logout}>Log out</button>
          </div>
        ) : !loading ? (
          <div className="user-header">
            <NavLink to="/login">Log in</NavLink>
          </div>
        ) : null}
      </nav>
      <Routes>
        <Route path="/" element={<QueryPage />} />
        <Route path="/upload" element={authed ? <UploadPage /> : loading ? null : <Navigate to="/login" />} />
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/figures" element={<FiguresPage />} />
        <Route path="/projects" element={authed ? <ProjectsPage /> : loading ? null : <Navigate to="/login" />} />
        <Route path="/admin" element={authed && user?.is_admin ? <AdminPage /> : loading ? null : <Navigate to="/" />} />
        <Route path="/login" element={authed ? <Navigate to="/" /> : <LoginPage />} />
        <Route path="/register" element={authed ? <Navigate to="/" /> : <RegisterPage />} />
      </Routes>
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <ProjectProvider>
          <Shell />
        </ProjectProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}
