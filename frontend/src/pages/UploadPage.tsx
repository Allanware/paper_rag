import { useState, useCallback, useEffect } from "react";
import { uploadPdf, addByDoi, parseBib } from "../api";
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
  const [bibResults, setBibResults] = useState<any>(null);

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

  const handleBib = async (file: File) => {
    setLoading(true);
    setWarnings([]);
    setElapsed(0);
    setBibResults(null);
    const start = Date.now();
    const timer = setInterval(() => setElapsed(Math.floor((Date.now() - start) / 1000)), 1000);

    try {
      setStatus(`Parsing ${file.name}...`);
      setStatusType("loading");

      const { entries } = await parseBib(file);
      if (entries.length === 0) {
        setStatus("No entries found in .bib file.");
        setStatusType("warning");
        return;
      }

      const withDoi = entries.filter((e) => e.doi);
      const skipped = entries.filter((e) => !e.doi);
      const results: any[] = skipped.map((e) => ({
        title: e.title,
        skipped: true,
        reason: "no DOI",
      }));

      if (withDoi.length === 0) {
        setBibResults({ results });
        setStatus(`${entries.length} entries found but none have a DOI.`);
        setStatusType("warning");
        return;
      }

      for (let i = 0; i < withDoi.length; i++) {
        const entry = withDoi[i];
        setStatus(`Processing ${i + 1} of ${withDoi.length}: "${entry.title}"...`);

        try {
          const res = await addByDoi(entry.doi!, uploadOpts);
          results.push(res);
        } catch (err: any) {
          results.push({
            title: entry.title,
            doi: entry.doi,
            error: err.response?.data?.detail || err.message,
          });
        }

        setBibResults({
          total: entries.length,
          results: [...results],
        });
      }

      const ingested = results.filter((r) => r.chunks > 0 && !r.duplicate).length;
      const duplicates = results.filter((r) => r.duplicate).length;
      const errors = results.filter((r) => r.error).length;

      if (ingested > 0) {
        setStatus(`Done — ${ingested} ingested, ${duplicates} duplicates, ${errors} errors, ${skipped.length} skipped (no DOI).`);
        setStatusType("success");
      } else {
        setStatus(`Done — ${duplicates} duplicates, ${errors} errors, ${skipped.length} skipped (no DOI). No new papers ingested.`);
        setStatusType("warning");
      }
    } catch (err: any) {
      setStatus(`Error: ${err.message}`);
      setStatusType("error");
    } finally {
      clearInterval(timer);
      setLoading(false);
    }
  };

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files[0];
    if (!file) return;
    if (file.type === "application/pdf") {
      handleUpload(file);
    } else if (file.name.endsWith(".bib")) {
      handleBib(file);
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
        <p>Drag & drop a PDF or a Zotero .bib file here</p>
        <p className="drop-hint">or</p>
        <input
          type="file"
          accept=".pdf,.bib"
          disabled={loading}
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (!file) return;
            if (file.name.endsWith(".bib")) handleBib(file);
            else handleUpload(file);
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

      {bibResults?.results && (
        <div className="bib-results">
          <h3>Import Details</h3>
          <table className="bib-results-table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {bibResults.results.map((r: any, i: number) => (
                <tr key={i}>
                  <td>{r.title || r.doi || "Unknown"}</td>
                  <td>
                    {r.skipped ? (
                      <span className="chip chip-skip">Skipped — {r.reason}</span>
                    ) : r.error ? (
                      <span className="chip chip-error">{r.error}</span>
                    ) : r.duplicate ? (
                      <span className="chip chip-dup">Duplicate</span>
                    ) : r.shared ? (
                      <span className="chip chip-ok">Shared</span>
                    ) : r.chunks ? (
                      <span className="chip chip-ok">Success</span>
                    ) : (
                      <span className="chip chip-skip">No chunks</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
