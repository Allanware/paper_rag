import { useState, useCallback, useEffect, useRef } from "react";
import { uploadPdf, addByDoi, parseBib, pollJob, type JobStatus, type StageStatus } from "../api";
import { useProject } from "../contexts/ProjectContext";
import { useAuth } from "../contexts/AuthContext";
import ScopeSelector from "../components/ScopeSelector";

type StatusType = "loading" | "success" | "warning" | "error" | "";

const STAGE_NAMES = ["fetch", "parse", "embed", "route"] as const;
type StageName = (typeof STAGE_NAMES)[number];

const STAGE_LABELS: Record<StageName, string> = {
  fetch: "Fetch",
  parse: "Parse",
  embed: "Embed",
  route: "Route",
};

function StageIndicator({ stages, chunks }: { stages: Record<StageName, StageStatus>; chunks?: number }) {
  return (
    <span className="stage-indicators">
      {STAGE_NAMES.map((name) => {
        const s = stages[name];
        let icon = "\u00B7"; // middle dot — pending
        let cls = "stage-chip stage-pending";
        if (s === "in_progress") { icon = "\u25CB"; cls = "stage-chip stage-active"; }   // ○
        else if (s === "done") { icon = "\u2713"; cls = "stage-chip stage-done"; }        // ✓
        else if (s === "failed") { icon = "\u2717"; cls = "stage-chip stage-failed"; }    // ✗
        const suffix = name === "embed" && s === "done" && chunks ? ` (${chunks})` : "";
        return (
          <span key={name} className={cls}>
            {icon} {STAGE_LABELS[name]}{suffix}
          </span>
        );
      })}
    </span>
  );
}

const DEFAULT_STAGES: Record<StageName, StageStatus> = {
  fetch: "pending", parse: "pending", embed: "pending", route: "pending",
};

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
  const [stages, setStages] = useState<Record<StageName, StageStatus>>(DEFAULT_STAGES);
  const [showStages, setShowStages] = useState(false);
  const [jobChunks, setJobChunks] = useState<number | undefined>(undefined);
  const stopPollRef = useRef<(() => void) | null>(null);

  const isCore = scope === "core";
  const uploadOpts = isCore
    ? { core: true }
    : { project: scope };

  const cleanup = () => {
    if (stopPollRef.current) {
      stopPollRef.current();
      stopPollRef.current = null;
    }
  };

  const withTimer = async (fn: () => Promise<void>) => {
    setLoading(true);
    setWarnings([]);
    setElapsed(0);
    setStages({ ...DEFAULT_STAGES });
    setShowStages(true);
    setJobChunks(undefined);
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
    } else if (res.error) {
      setStatus(`Error: ${res.error}`);
      setStatusType("error");
    } else {
      setStatus(`${label} "${res.title}" — ${res.chunks} chunks indexed.`);
      setStatusType("success");
    }
    if (res.warnings?.length) setWarnings(res.warnings);
  };

  const waitForJob = (jobId: string): Promise<JobStatus> => {
    return new Promise((resolve) => {
      const stop = pollJob(jobId, (job) => {
        setStages({ ...job.stages });
        if (job.status === "completed" || job.status === "failed") {
          if (job.result) setJobChunks((job.result.chunks as number) || undefined);
          resolve(job);
        }
      });
      stopPollRef.current = stop;
    });
  };

  const handleUpload = async (file: File) => {
    await withTimer(async () => {
      setStatus(`Uploading and indexing ${file.name}...`);
      setStatusType("loading");
      try {
        const { job_id } = await uploadPdf(file, uploadOpts);
        const job = await waitForJob(job_id);
        if (job.status === "completed" && job.result) {
          showResult(job.result, "Uploaded");
        } else {
          setStatus(`Error: ${job.error || "Ingestion failed"}`);
          setStatusType("error");
        }
      } catch (err: any) {
        setStatus(`Error: ${err.message}`);
        setStatusType("error");
      } finally {
        cleanup();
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
        const { job_id } = await addByDoi(doi, uploadOpts);
        const job = await waitForJob(job_id);
        if (job.status === "completed" && job.result) {
          showResult(job.result, "Added");
          if (!job.result.error) setDoi("");
        } else {
          setStatus(`Error: ${job.error || "Ingestion failed"}`);
          setStatusType("error");
        }
      } catch (err: any) {
        setStatus(`Error: ${err.message}`);
        setStatusType("error");
      } finally {
        cleanup();
      }
    });
  };

  const handleBib = async (file: File) => {
    setLoading(true);
    setWarnings([]);
    setElapsed(0);
    setBibResults(null);
    setShowStages(false);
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

      // Deduplicate by DOI — prevent submitting the same paper twice
      const seenDois = new Set<string>();
      const withDoi: typeof entries = [];
      const skipped: typeof entries = [];
      for (const e of entries) {
        if (!e.doi) {
          skipped.push(e);
        } else if (seenDois.has(e.doi.toLowerCase())) {
          skipped.push({ ...e, doi: null }); // treat duplicate DOI as skipped
        } else {
          seenDois.add(e.doi.toLowerCase());
          withDoi.push(e);
        }
      }
      const results: any[] = skipped.map((e) => ({
        title: e.title,
        skipped: true,
        reason: e.doi === null ? "no DOI" : "duplicate DOI in file",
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
          const { job_id } = await addByDoi(entry.doi!, uploadOpts);
          // For bib entries, track per-entry stages inline
          const bibStages = { ...DEFAULT_STAGES };
          const job = await new Promise<JobStatus>((resolve) => {
            const stop = pollJob(job_id, (job) => {
              Object.assign(bibStages, job.stages);
              // Update the bib results table in-place with stage progress
              const currentResults = [...results];
              const entryIdx = currentResults.findIndex(
                (r) => r._job_id === job_id
              );
              if (entryIdx >= 0) {
                currentResults[entryIdx] = {
                  ...currentResults[entryIdx],
                  _stages: { ...job.stages },
                  _status: job.status,
                };
                setBibResults({ total: entries.length, results: currentResults });
              }
              if (job.status === "completed" || job.status === "failed") {
                resolve(job);
              }
            });
            // Push a placeholder for this entry so we can track it
            results.push({
              title: entry.title,
              doi: entry.doi,
              _job_id: job_id,
              _stages: bibStages,
              _status: "running",
            });
            setBibResults({ total: entries.length, results: [...results] });
            stopPollRef.current = stop;
          });

          // Replace the placeholder with the final result
          const idx = results.findIndex((r) => r._job_id === job_id);
          if (idx >= 0) {
            if (job.status === "completed" && job.result) {
              results[idx] = {
                ...job.result,
                title: ((job.result.title as string) && (job.result.title as string) !== "Untitled") ? (job.result.title as string) : entry.title,
                _stages: job.stages,
                _status: "completed",
              };
            } else {
              results[idx] = {
                title: entry.title,
                doi: entry.doi,
                error: job.error || "Ingestion failed",
                _stages: job.stages,
                _status: "failed",
              };
            }
          }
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
      cleanup();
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
          {showStages && <StageIndicator stages={stages} chunks={jobChunks} />}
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
                <th>Progress</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {bibResults.results.map((r: any, i: number) => (
                <tr key={i}>
                  <td>{r.title || r.doi || "Unknown"}</td>
                  <td>
                    {r._stages ? (
                      <StageIndicator stages={r._stages} chunks={r.chunks} />
                    ) : null}
                  </td>
                  <td>
                    {r.skipped ? (
                      <span className="chip chip-skip">Skipped — {r.reason}</span>
                    ) : r.error ? (
                      <span className="chip chip-error">{r.error}</span>
                    ) : r._status === "running" ? (
                      <span className="chip chip-loading">Processing...</span>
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
