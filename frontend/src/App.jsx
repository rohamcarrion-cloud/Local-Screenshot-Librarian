import { useEffect, useMemo, useState } from "react";

async function api(path, options) {
  const response = await fetch(path, options);
  const contentType = response.headers.get("content-type") || "";
  const payload = contentType.includes("application/json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const message =
      payload && payload.error ? payload.error : `Request failed: ${response.status}`;
    throw new Error(message);
  }
  return payload;
}

function FolderBrowser({ startPath, onClose, onChoose }) {
  const [browse, setBrowse] = useState(null);
  const [error, setError] = useState("");

  async function load(path) {
    setError("");
    try {
      const query = path ? `?path=${encodeURIComponent(path)}` : "";
      setBrowse(await api(`/api/browse${query}`));
    } catch (err) {
      setError(err.message);
    }
  }

  useEffect(() => {
    load(startPath);
  }, [startPath]);

  return (
    <div className="modal-backdrop" role="dialog" aria-label="Choose a folder">
      <div className="modal">
        <header>
          <h2>Choose a folder</h2>
          <button type="button" className="ghost" onClick={onClose}>
            Close
          </button>
        </header>
        {browse && (
          <>
            <p className="path-line">{browse.path}</p>
            <div className="browser-actions">
              <button type="button" onClick={() => load(browse.parent)}>
                Up
              </button>
              <button
                type="button"
                className="primary"
                onClick={() => onChoose(browse.path)}
              >
                Watch this folder
              </button>
            </div>
            <ul className="folder-list">
              {browse.folders.map((folder) => (
                <li key={folder.path}>
                  <button type="button" onClick={() => load(folder.path)}>
                    {folder.name}
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
        {error && <p className="error">{error}</p>}
      </div>
    </div>
  );
}

export default function App() {
  const [status, setStatus] = useState({
    watch_folder: "",
    watching: false,
    last_error: "",
    last_import: "",
  });
  const [folderInput, setFolderInput] = useState("");
  const [browserOpen, setBrowserOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [tagFilter, setTagFilter] = useState("");
  const [screenshots, setScreenshots] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [tagDraft, setTagDraft] = useState("");
  const [revealInfo, setRevealInfo] = useState(null);
  const [error, setError] = useState("");

  const selected = useMemo(
    () => screenshots.find((item) => item.id === selectedId) || null,
    [screenshots, selectedId]
  );

  async function refreshStatus() {
    const next = await api("/api/status");
    setStatus(next);
    if (!folderInput && next.watch_folder) {
      setFolderInput(next.watch_folder);
    }
  }

  async function refreshScreenshots() {
    const params = new URLSearchParams();
    if (query.trim()) params.set("q", query.trim());
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    if (tagFilter.trim()) params.set("tag", tagFilter.trim());
    const records = await api(`/api/screenshots?${params.toString()}`);
    setScreenshots(records);
    if (selectedId && !records.some((item) => item.id === selectedId)) {
      setSelectedId(records[0] ? records[0].id : null);
    } else if (!selectedId && records[0]) {
      setSelectedId(records[0].id);
    }
  }

  useEffect(() => {
    let cancelled = false;
    async function tick() {
      try {
        await refreshStatus();
        await refreshScreenshots();
        if (!cancelled) setError("");
      } catch (err) {
        if (!cancelled) setError(err.message);
      }
    }
    tick();
    const timer = setInterval(tick, 1500);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [query, dateFrom, dateTo, tagFilter, selectedId]);

  async function watchFolder(path) {
    setError("");
    try {
      const next = await api("/api/watch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path }),
      });
      setStatus(next);
      setFolderInput(next.watch_folder);
      setBrowserOpen(false);
      await refreshScreenshots();
    } catch (err) {
      setError(err.message);
    }
  }

  async function addTag(event) {
    event.preventDefault();
    if (!selected || !tagDraft.trim()) return;
    try {
      const record = await api(`/api/screenshots/${selected.id}/tags`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tag: tagDraft.trim() }),
      });
      setTagDraft("");
      setScreenshots((current) =>
        current.map((item) => (item.id === record.id ? record : item))
      );
    } catch (err) {
      setError(err.message);
    }
  }

  async function revealOriginal() {
    if (!selected) return;
    try {
      const info = await api(`/api/screenshots/${selected.id}/reveal`, {
        method: "POST",
      });
      setRevealInfo(info);
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <div className="app">
      <header className="top">
        <div>
          <p className="eyebrow">Local only</p>
          <h1>Screenshot Librarian</h1>
        </div>
        <p className="status-pill">
          {status.watching
            ? `Watching ${status.watch_folder}`
            : "No folder selected"}
        </p>
      </header>

      <section className="watch-panel">
        <label htmlFor="folder-path">Screenshot folder</label>
        <div className="watch-row">
          <input
            id="folder-path"
            value={folderInput}
            onChange={(event) => setFolderInput(event.target.value)}
            placeholder="/path/to/screenshots"
          />
          <button type="button" onClick={() => setBrowserOpen(true)}>
            Browse
          </button>
          <button
            type="button"
            className="primary"
            onClick={() => watchFolder(folderInput)}
          >
            Watch folder
          </button>
        </div>
        {status.last_import && (
          <p className="hint">Last import: {status.last_import}</p>
        )}
        {status.last_error && <p className="error">{status.last_error}</p>}
      </section>

      <section className="filters">
        <label>
          Search OCR text
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search text in screenshots"
          />
        </label>
        <label>
          From date
          <input
            type="date"
            value={dateFrom}
            onChange={(event) => setDateFrom(event.target.value)}
          />
        </label>
        <label>
          To date
          <input
            type="date"
            value={dateTo}
            onChange={(event) => setDateTo(event.target.value)}
          />
        </label>
        <label>
          Tag
          <input
            value={tagFilter}
            onChange={(event) => setTagFilter(event.target.value)}
            placeholder="Filter by tag"
          />
        </label>
      </section>

      {error && <p className="error banner">{error}</p>}

      <main className="layout">
        <section className="gallery" aria-label="Screenshot gallery">
          {screenshots.length === 0 ? (
            <p className="empty">
              No screenshots match. Watch a folder or clear the filters.
            </p>
          ) : (
            screenshots.map((shot) => (
              <button
                type="button"
                key={shot.id}
                className={
                  shot.id === selectedId ? "card selected" : "card"
                }
                onClick={() => {
                  setSelectedId(shot.id);
                  setRevealInfo(null);
                }}
              >
                <img
                  src={`/api/screenshots/${shot.id}/thumb`}
                  alt={`Thumbnail of ${shot.filename}`}
                />
                <span className="card-name">{shot.filename}</span>
                <span className="card-date">{shot.file_date}</span>
              </button>
            ))
          )}
        </section>

        <aside className="detail">
          {selected ? (
            <>
              <h2>{selected.filename}</h2>
              <img
                className="original"
                src={`/api/screenshots/${selected.id}/original`}
                alt={`Original screenshot ${selected.filename}`}
              />
              <dl>
                <div>
                  <dt>Original path</dt>
                  <dd>{selected.original_path}</dd>
                </div>
                <div>
                  <dt>Date</dt>
                  <dd>{selected.file_date}</dd>
                </div>
                <div>
                  <dt>Imported</dt>
                  <dd>{selected.imported_at}</dd>
                </div>
                <div>
                  <dt>Size</dt>
                  <dd>{selected.file_size} bytes</dd>
                </div>
              </dl>
              <h3>OCR text</h3>
              <pre>{selected.ocr_text || "(no text found)"}</pre>
              <h3>Tags</h3>
              <ul className="tags">
                {selected.tags.length === 0 && <li className="hint">No tags yet</li>}
                {selected.tags.map((tag) => (
                  <li key={tag}>{tag}</li>
                ))}
              </ul>
              <form className="tag-form" onSubmit={addTag}>
                <input
                  value={tagDraft}
                  onChange={(event) => setTagDraft(event.target.value)}
                  placeholder="Add a tag"
                  aria-label="Add a tag"
                />
                <button type="submit" className="primary">
                  Add tag
                </button>
              </form>
              <button type="button" className="reveal" onClick={revealOriginal}>
                Reveal original file
              </button>
              {revealInfo && (
                <p className="reveal-result">
                  Original file: {revealInfo.original_path}
                  {revealInfo.opened
                    ? ` (shown in folder ${revealInfo.folder || ""})`
                    : " (path shown; folder view did not launch)"}
                </p>
              )}
            </>
          ) : (
            <p className="empty">Select a screenshot to inspect it.</p>
          )}
        </aside>
      </main>

      {browserOpen && (
        <FolderBrowser
          startPath={folderInput || status.watch_folder}
          onClose={() => setBrowserOpen(false)}
          onChoose={watchFolder}
        />
      )}
    </div>
  );
}
