import { useState, useCallback } from "react";
import { uploadPdf, addByDoi } from "../api";
import { useProject } from "../contexts/ProjectContext";
import ScopeSelector from "../components/ScopeSelector";

export default function UploadPage() {
  const { scope } = useProject();
  const [doi, setDoi] = useState("");
  const [status, setStatus] = useState("");
  const [dragging, setDragging] = useState(false);

  const isCore = scope === "core" || scope === "all";
  const uploadOpts = isCore
    ? { core: true }
    : { project: scope };

  const handleUpload = async (file: File) => {
    setStatus(`Uploading ${file.name}...`);
    try {
      const res = await uploadPdf(file, uploadOpts);
      setStatus(`Uploaded "${res.title}" — ${res.chunks} chunks indexed.`);
    } catch (err: any) {
      setStatus(`Error: ${err.message}`);
    }
  };

  const handleDoi = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!doi.trim()) return;
    setStatus("Fetching paper by DOI...");
    try {
      const res = await addByDoi(doi, uploadOpts);
      if (res.error) {
        setStatus(`Error: ${res.error}`);
      } else {
        setStatus(`Added "${res.title}" — ${res.chunks} chunks indexed.`);
      }
    } catch (err: any) {
      setStatus(`Error: ${err.message}`);
    }
  };

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const files = e.dataTransfer.files;
    if (files.length > 0 && files[0].type === "application/pdf") {
      handleUpload(files[0]);
    }
  }, [scope]);

  return (
    <div>
      <h1>Upload Papers</h1>
      <ScopeSelector showAll={false} />

      <div
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
        style={{
          border: `2px dashed ${dragging ? "#007bff" : "#ccc"}`,
          borderRadius: "8px",
          padding: "2rem",
          textAlign: "center",
          marginBottom: "1.5rem",
          backgroundColor: dragging ? "#f0f7ff" : "transparent",
        }}
      >
        <p>Drag & drop a PDF here</p>
        <p style={{ color: "#666", fontSize: "0.9rem" }}>or</p>
        <input
          type="file"
          accept=".pdf"
          onChange={(e) => {
            if (e.target.files?.[0]) handleUpload(e.target.files[0]);
          }}
        />
      </div>

      <h2>Add by DOI</h2>
      <form onSubmit={handleDoi} style={{ display: "flex", gap: "0.5rem" }}>
        <input
          type="text"
          value={doi}
          onChange={(e) => setDoi(e.target.value)}
          placeholder="https://doi.org/10.1234/..."
          style={{ padding: "0.5rem", flex: 1 }}
        />
        <button type="submit" style={{ padding: "0.5rem 1rem" }}>Add</button>
      </form>

      {status && <p style={{ marginTop: "1rem", fontStyle: "italic" }}>{status}</p>}
    </div>
  );
}
