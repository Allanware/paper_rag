import { BrowserRouter, Routes, Route, NavLink } from "react-router-dom";
import { ProjectProvider } from "./contexts/ProjectContext";
import QueryPage from "./pages/QueryPage";
import UploadPage from "./pages/UploadPage";
import LibraryPage from "./pages/LibraryPage";

export default function App() {
  return (
    <BrowserRouter>
      <ProjectProvider>
        <div style={{ maxWidth: 960, margin: "0 auto", padding: "1rem" }}>
          <nav style={{ display: "flex", gap: "1rem", marginBottom: "0.75rem", borderBottom: "1px solid #ddd", paddingBottom: "0.5rem" }}>
            <NavLink to="/" style={({ isActive }) => ({ fontWeight: isActive ? "bold" : "normal" })}>Query</NavLink>
            <NavLink to="/upload" style={({ isActive }) => ({ fontWeight: isActive ? "bold" : "normal" })}>Upload</NavLink>
            <NavLink to="/library" style={({ isActive }) => ({ fontWeight: isActive ? "bold" : "normal" })}>Library</NavLink>
          </nav>
          <Routes>
            <Route path="/" element={<QueryPage />} />
            <Route path="/upload" element={<UploadPage />} />
            <Route path="/library" element={<LibraryPage />} />
          </Routes>
        </div>
      </ProjectProvider>
    </BrowserRouter>
  );
}
