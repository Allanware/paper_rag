import { useState, useCallback } from "react";
import { uploadPdf, addByDoi } from "../api";
import { useProject } from "../contexts/ProjectContext";
import ScopeSelector from "../components/ScopeSelector";

type StatusType = "loading" | "success" | "warning" | "error" | "";

export default function UploadPage() {
  const { scope, setScope } = useProject();
  // Upload doesn't support "all" — default to core
  if (scope === "all") setScope("core");
  const [doi, setDoi] = useState("");
  const [status, setStatus] = useState("");
  const [statusType, setStatusType] = useState<StatusType>("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [elapsed, setElapsed] = useState(0);

  const isCore = scope === "core" || scope === "all";
  const uploadOpts = isCore
    ? { core: true }
    : { project: scope };

  const withTimer = async (fn: () => Promise<void>) => {
    setLoading(true);
    setWarnings([]);
    setElapsed(0);
    const start = Date.now();
    const timer = setInterval(() => setElapsed(Math.floor((Date.now() - start) / 1000)), 1000);
    try {
      await fn();
    } finally {
      clearInterval(timer);
      setLoading(false);
    }
  };

  const showResult = (res: any, label: string) => {
    if (res.duplicate) {
      setStatus(`"${res.title}" is already in the library.`);
      setStatusType("warning");
    } else {
      setStatus(`${label} "${res.title}" — ${res.chunks} chunks indexed.`);
      setStatusType("success");
    }
    if (res.warnings?.length) setWarnings(res.warnings);
  };

  const handleUpload = async (file: File) => {
    await withTimer(async () => {
      setStatus(`Parsing and indexing ${file.name}...`);
      setStatusType("loading");
      try {
        const res = await uploadPdf(file, uploadOpts);
        showResult(res, "Uploaded");
      } catch (err: any) {
        setStatus(`Error: ${err.message}`);
        setStatusType("error");
      }
    });
  };

  const handleDoi = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!doi.trim()) return;
    await withTimer(async () => {
      setStatus("Fetching PDF and indexing...");
      setStatusType("loading");
      try {
        const res = await addByDoi(doi, uploadOpts);
        if (res.error) {
          setStatus(`Error: ${res.error}`);
          setStatusType("error");
        } else {
          showResult(res, "Added");
          setDoi("");
        }
      } catch (err: any) {
        setStatus(`Error: ${err.message}`);
        setStatusType("error");
      }
    });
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
          disabled={loading}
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
          disabled={loading}
        />
        <button type="submit" style={{ padding: "0.5rem 1rem" }} disabled={loading}>
          {loading ? "Processing..." : "Add"}
        </button>
      </form>

      {status && (
        <div style={{
          marginTop: "1rem",
          padding: "0.75rem 1rem",
          borderRadius: "6px",
          backgroundColor:
            statusType === "error" ? "#fef2f2" :
            statusType === "success" ? "#f0fdf4" :
            statusType === "warning" ? "#fffbeb" : "#f0f7ff",
          borderLeft: `4px solid ${
            statusType === "error" ? "#ef4444" :
            statusType === "success" ? "#22c55e" :
            statusType === "warning" ? "#f59e0b" : "#3b82f6"
          }`,
        }}>
          <p style={{ margin: 0 }}>
            {statusType === "loading" && <span style={{ marginRight: "0.5rem" }}>&#9203;</span>}
            {status}
            {statusType === "loading" && elapsed > 0 && (
              <span style={{ color: "#888", marginLeft: "0.5rem" }}>({elapsed}s)</span>
            )}
          </p>
          {warnings.map((w, i) => (
            <p key={i} style={{ margin: "0.25rem 0 0", fontSize: "0.85rem", color: "#92400e" }}>
              Warning: {w}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}
