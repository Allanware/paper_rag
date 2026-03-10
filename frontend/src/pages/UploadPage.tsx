import { useState, useCallback, useEffect } from "react";
import { uploadPdf, addByDoi } from "../api";
import { useProject } from "../contexts/ProjectContext";
import { useAuth } from "../contexts/AuthContext";
import ScopeSelector from "../components/ScopeSelector";

type StatusType = "loading" | "success" | "warning" | "error" | "";

export default function UploadPage() {
  const { scope, setScope, projects } = useProject();
  const { user } = useAuth();
  const isAdmin = !!user?.is_admin;

  // Non-admin on "core" scope: redirect to first project or show nothing
  useEffect(() => {
    if (!isAdmin && scope === "core") {
      if (projects.length > 0) setScope(projects[0].name);
    }
  }, [isAdmin, scope, projects]);

  const [doi, setDoi] = useState("");
  const [status, setStatus] = useState("");
  const [statusType, setStatusType] = useState<StatusType>("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [elapsed, setElapsed] = useState(0);

  const isCore = scope === "core";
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
      setStatus(res.message || `"${res.title}" is already in the library.`);
      setStatusType("warning");
    } else if (res.shared || res.moved_to_core) {
      setStatus(res.message || `"${res.title}" has been updated.`);
      setStatusType("success");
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
        if (res.error) {
          setStatus(`Error: ${res.error}`);
          setStatusType("error");
        } else {
          showResult(res, "Uploaded");
        }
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
      <h1 className="page-title">Upload Papers to a Project</h1>
      <ScopeSelector hideCore={!isAdmin} />

      <div
        className={`drop-zone${dragging ? " dragging" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        <p>Drag & drop a PDF here</p>
        <p className="drop-hint">or</p>
        <input
          type="file"
          accept=".pdf"
          disabled={loading}
          onChange={(e) => {
            if (e.target.files?.[0]) handleUpload(e.target.files[0]);
          }}
        />
      </div>

      <h2 className="page-subtitle">Add by DOI</h2>
      <form onSubmit={handleDoi} className="doi-form">
        <input
          type="text"
          value={doi}
          onChange={(e) => setDoi(e.target.value)}
          placeholder="https://doi.org/10.1234/..."
          disabled={loading}
        />
        <button type="submit" className="btn btn-primary" disabled={loading}>
          {loading ? "Processing..." : "Add"}
        </button>
      </form>

      {status && (
        <div className={`status-banner ${statusType}`}>
          <p>
            {statusType === "loading" && <span style={{ marginRight: "0.5rem" }}>&#9203;</span>}
            {status}
            {statusType === "loading" && elapsed > 0 && (
              <span className="timer">({elapsed}s)</span>
            )}
          </p>
          {warnings.map((w, i) => (
            <p key={i} className="warning-line">
              Warning: {w}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}
