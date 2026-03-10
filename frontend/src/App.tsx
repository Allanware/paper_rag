import { BrowserRouter, Routes, Route, NavLink, Navigate } from "react-router-dom";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { ProjectProvider } from "./contexts/ProjectContext";
import useIsMobile from "./hooks/useIsMobile";
import QueryPage from "./pages/QueryPage";
import UploadPage from "./pages/UploadPage";
import LibraryPage from "./pages/LibraryPage";
import ProjectsPage from "./pages/ProjectsPage";
import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";
import AdminPage from "./pages/AdminPage";

function Shell() {
  const { user, logout } = useAuth();
  const isMobile = useIsMobile();

  return (
    <div className="app-shell">
      <nav className="app-nav">
        <NavLink to="/" end>Query</NavLink>
        <NavLink to="/library">Library</NavLink>
        {user && !isMobile && <NavLink to="/upload">Upload</NavLink>}
        {user && <NavLink to="/projects">Projects</NavLink>}
        {user?.is_admin && !isMobile && <NavLink to="/admin">Admin</NavLink>}
        {user ? (
          <div className="user-header">
            <span>{user.username}</span>
            {user.is_admin && <span className="admin-badge">admin</span>}
            <button onClick={logout}>Log out</button>
          </div>
        ) : (
          <div className="user-header">
            <NavLink to="/login">Log in</NavLink>
          </div>
        )}
      </nav>
      <Routes>
        <Route path="/" element={<QueryPage />} />
        <Route path="/upload" element={user ? <UploadPage /> : <Navigate to="/login" />} />
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/projects" element={user ? <ProjectsPage /> : <Navigate to="/login" />} />
        <Route path="/admin" element={user?.is_admin ? <AdminPage /> : <Navigate to="/" />} />
        <Route path="/login" element={user ? <Navigate to="/" /> : <LoginPage />} />
        <Route path="/register" element={user ? <Navigate to="/" /> : <RegisterPage />} />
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
