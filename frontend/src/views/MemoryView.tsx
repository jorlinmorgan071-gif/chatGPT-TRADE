/**
 * Long-term memory — search, inspect, correct, delete, export.
 * Every action is a real API call; destructive actions confirm first and
 * update the UI only after the server confirms.
 */
import { useCallback, useEffect, useState } from "react";
import { memories } from "@/api/endpoints";
import { MEMORY_KINDS, type Memory } from "@/api/types";
import { ErrorBanner } from "@/components/ErrorBanner";
import { EmptyState, Loading, Modal, formatTime } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";

interface EditorState {
  mode: "create" | "edit";
  memory?: Memory;
  title: string;
  content: string;
  kind: string;
  tags: string;
  importance: number;
}

export function MemoryView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [list, setList] = useState<Memory[] | null>(null);
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [tag, setTag] = useState("");
  const [editor, setEditor] = useState<EditorState | null>(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState<Memory | null>(null);
  const [busyDelete, setBusyDelete] = useState(false);

  const active = stage === "active";

  const search = useCallback(async () => {
    try {
      const result = await memories.search({
        q: q.trim() || undefined,
        kind: kind || undefined,
        tag: tag.trim() || undefined,
        limit: 100,
      });
      setList(result.items);
      clear();
    } catch (err) {
      capture(err);
    }
  }, [q, kind, tag, capture, clear]);

  useEffect(() => {
    if (!active) return;
    // Debounced search-as-you-type: one request per settled input, not per key.
    const id = setTimeout(() => void search(), 250);
    return () => clearTimeout(id);
  }, [active, search]);

  async function save() {
    if (!editor) return;
    setSaving(true);
    try {
      const tags = editor.tags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean)
        .slice(0, 16);
      if (editor.mode === "create") {
        const created = await memories.create({
          title: editor.title.trim(),
          content: editor.content,
          kind: editor.kind,
          tags,
          importance: editor.importance,
        });
        setList((current) => [created, ...(current ?? [])]);
      } else if (editor.memory) {
        const updated = await memories.update(editor.memory.id, {
          title: editor.title.trim(),
          content: editor.content,
          kind: editor.kind,
          tags,
          importance: editor.importance,
        });
        setList((current) =>
          (current ?? []).map((m) => (m.id === updated.id ? updated : m)),
        );
      }
      setEditor(null);
      clear();
    } catch (err) {
      capture(err);
      setEditor(null);
    } finally {
      setSaving(false);
    }
  }

  async function confirmDelete() {
    if (!deleting) return;
    setBusyDelete(true);
    try {
      await memories.delete(deleting.id);
      // Server confirmed (204) — now, and only now, update the UI.
      setList((current) => (current ?? []).filter((m) => m.id !== deleting.id));
      setDeleting(null);
      clear();
    } catch (err) {
      capture(err);
      setDeleting(null);
    } finally {
      setBusyDelete(false);
    }
  }

  async function exportAll() {
    try {
      const data = await memories.exportAll();
      const blob = new Blob([JSON.stringify(data, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `moneypulator-memory-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      capture(err);
    }
  }

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>Memory</h1>
          <p>
            Your long-term memory store on the platform — separate from
            conversation history, scoped to your account.
          </p>
        </div>
        <div style={{ display: "flex", gap: "var(--space-3)" }}>
          <button className="btn" onClick={() => void exportAll()}>
            Export JSON
          </button>
          <button
            className="btn btn-primary"
            onClick={() =>
              setEditor({
                mode: "create",
                title: "",
                content: "",
                kind: "note",
                tags: "",
                importance: 0,
              })
            }
          >
            + New memory
          </button>
        </div>
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void search()} />
        </div>
      ) : null}

      <div className="filter-bar">
        <input
          className="input"
          placeholder="Search title & content…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Search memories"
          style={{ minWidth: 240 }}
        />
        <select
          className="select"
          value={kind}
          onChange={(e) => setKind(e.target.value)}
          aria-label="Filter by kind"
        >
          <option value="">All kinds</option>
          {MEMORY_KINDS.map((k) => (
            <option key={k} value={k}>{k}</option>
          ))}
        </select>
        <input
          className="input"
          placeholder="Tag"
          value={tag}
          onChange={(e) => setTag(e.target.value)}
          aria-label="Filter by tag"
          style={{ minWidth: 120 }}
        />
      </div>

      {list === null ? (
        <Loading>Loading memory…</Loading>
      ) : list.length === 0 ? (
        <EmptyState
          title="No memories found"
          hint="Saved research notes, preferences and decisions appear here."
        />
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
          {list.map((m) => (
            <article key={m.id} className="panel memory-card">
              <div className="memory-card-head">
                <div>
                  <div className="memory-title">{m.title}</div>
                  <div className="faint">
                    {m.kind} · importance {m.importance} · updated {formatTime(m.updated_at)} · source {m.source}
                  </div>
                </div>
                <div style={{ display: "flex", gap: "var(--space-2)", flex: "none" }}>
                  <button
                    className="btn btn-sm"
                    onClick={() =>
                      setEditor({
                        mode: "edit",
                        memory: m,
                        title: m.title,
                        content: m.content,
                        kind: m.kind,
                        tags: m.tags.join(", "),
                        importance: m.importance,
                      })
                    }
                  >
                    Correct
                  </button>
                  <button className="btn btn-sm btn-danger" onClick={() => setDeleting(m)}>
                    Delete
                  </button>
                </div>
              </div>
              <p className="memory-content">{m.content}</p>
              {m.tags.length > 0 ? (
                <div className="tag-row">
                  {m.tags.map((t) => (
                    <span className="tag" key={t}>#{t}</span>
                  ))}
                </div>
              ) : null}
            </article>
          ))}
        </div>
      )}

      {editor ? (
        <Modal
          title={editor.mode === "create" ? "New memory" : "Correct memory"}
          onClose={() => setEditor(null)}
          footer={
            <>
              <button className="btn" onClick={() => setEditor(null)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                disabled={saving || !editor.title.trim() || !editor.content.trim()}
                onClick={() => void save()}
              >
                {saving ? <span className="spinner" aria-hidden="true" /> : null}
                {editor.mode === "create" ? "Save" : "Save correction"}
              </button>
            </>
          }
        >
          <div className="field">
            <label className="label" htmlFor="mem-title">Title</label>
            <input
              id="mem-title"
              className="input"
              value={editor.title}
              maxLength={255}
              onChange={(e) => setEditor({ ...editor, title: e.target.value })}
            />
          </div>
          <div className="field">
            <label className="label" htmlFor="mem-content">Content</label>
            <textarea
              id="mem-content"
              className="textarea"
              value={editor.content}
              maxLength={50000}
              onChange={(e) => setEditor({ ...editor, content: e.target.value })}
            />
          </div>
          <div className="grid-2" style={{ gap: "var(--space-3)" }}>
            <div>
              <label className="label" htmlFor="mem-kind">Kind</label>
              <select
                id="mem-kind"
                className="select"
                value={editor.kind}
                onChange={(e) => setEditor({ ...editor, kind: e.target.value })}
              >
                {MEMORY_KINDS.map((k) => (
                  <option key={k} value={k}>{k}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label" htmlFor="mem-importance">Importance (0–10)</label>
              <input
                id="mem-importance"
                className="input mono tnum"
                type="number"
                min={0}
                max={10}
                value={editor.importance}
                onChange={(e) =>
                  setEditor({ ...editor, importance: Number(e.target.value) })
                }
              />
            </div>
          </div>
          <div className="field" style={{ marginTop: "var(--space-4)" }}>
            <label className="label" htmlFor="mem-tags">Tags (comma-separated)</label>
            <input
              id="mem-tags"
              className="input"
              value={editor.tags}
              onChange={(e) => setEditor({ ...editor, tags: e.target.value })}
              placeholder="risk, eurusd"
            />
          </div>
        </Modal>
      ) : null}

      {deleting ? (
        <Modal
          title="Delete memory"
          onClose={() => setDeleting(null)}
          footer={
            <>
              <button className="btn" onClick={() => setDeleting(null)}>
                Cancel
              </button>
              <button
                className="btn btn-danger"
                disabled={busyDelete}
                onClick={() => void confirmDelete()}
              >
                {busyDelete ? <span className="spinner" aria-hidden="true" /> : null}
                Delete permanently
              </button>
            </>
          }
        >
          <p>
            Delete <strong>{deleting.title}</strong>? This cannot be undone —
            the memory is removed from your account on the server.
          </p>
        </Modal>
      ) : null}
    </div>
  );
}
