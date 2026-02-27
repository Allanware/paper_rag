import { BrowserRouter, Routes, Route, NavLink } from "react-router-dom";
import { ProjectProvider } from "./contexts/ProjectContext";
import QueryPage from "./pages/QueryPage";
import UploadPage from "./pages/UploadPage";
import LibraryPage from "./pages/LibraryPage";

export default function App() {
  return (
    <BrowserRouter>
      <ProjectProvider>
        <div className="app-shell">
          <nav className="app-nav">
            <NavLink to="/" end>Query</NavLink>
            <NavLink to="/upload">Upload</NavLink>
            <NavLink to="/library">Library</NavLink>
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
