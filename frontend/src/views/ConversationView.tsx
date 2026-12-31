/**
 * Conversation — the workstation's core.
 *
 * Honesty contract for this view:
 * - Messages are stored/restored through the real conversation APIs.
 * - There is no conversational LLM in the platform (Mission 01 shipped
 *   none). The UI never fabricates an assistant reply. Instead, Research
 *   mode runs the real `research_question` workflow (deterministic math +
 *   memory recall) and renders its actual result, persisted as a `tool`
 *   message so history survives reload.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { conversations, missions } from "@/api/endpoints";
import type { Conversation, Mission, Message } from "@/api/types";
import { MissionResultCard } from "@/components/MissionCard";
import { ErrorBanner } from "@/components/ErrorBanner";
import { EmptyState, Loading, Modal, formatTime, relativeTime } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";

type ComposerMode = "note" | "research";

const MATH_WORDS = new Set([
  "sqrt", "ln", "log", "exp", "min", "max", "pow", "abs", "pi", "tau", "e",
]);

/** Transparent heuristic: candidate arithmetic a user very likely means. */
function looksLikeExpression(t: string): boolean {
  if (!/\d/.test(t)) return false;
  if (!/[+\-*/^%]/.test(t)) return false;
  const words = t.match(/[a-zA-Z]+/g) ?? [];
  return words.every((w) => MATH_WORDS.has(w.toLowerCase()));
}

export function extractExpressions(text: string): string[] {
  const candidates: string[] = [];
  for (const rawLine of text.split(/\n/)) {
    // Backticked spans win for that line — the user explicitly marked them.
    const backticks = rawLine.match(/`([^`\n]+)`/g);
    if (backticks) {
      candidates.push(...backticks.map((s) => s.slice(1, -1).trim()));
      continue;
    }
    const line = rawLine.trim().replace(/[.,;]+$/, "");
    if (line && looksLikeExpression(line)) candidates.push(line);
  }
  return [...new Set(candidates.filter(Boolean))].slice(0, 20);
}

/** Parse a persisted tool message into a Mission for rendering. */
function parseMissionMessage(m: Message): Mission | null {
  if (m.role !== "tool" || m.metadata?.kind !== "mission_result") return null;
  try {
    return JSON.parse(m.content) as Mission;
  } catch {
    return null;
  }
}

export function ConversationView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [conversationList, setConversationList] = useState<Conversation[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [mode, setMode] = useState<ComposerMode>("note");
  const [draft, setDraft] = useState("");
  const [expressions, setExpressions] = useState("");
  const [memoryQuery, setMemoryQuery] = useState("");
  const [sending, setSending] = useState(false);
  const [missionRunning, setMissionRunning] = useState(false);
  // Auto-detected expressions sync with the draft until the user edits them.
  const [expressionsDirty, setExpressionsDirty] = useState(false);
  const threadRef = useRef<HTMLDivElement>(null);

  const active = stage === "active";

  // ---- data loading -------------------------------------------------- //

  const loadConversations = useCallback(async () => {
    try {
      const result = await conversations.list(50);
      setConversationList(result.items);
      return result.items;
    } catch (err) {
      capture(err);
      return [];
    }
  }, [capture]);

  useEffect(() => {
    if (!active) return;
    void loadConversations().then((items) => {
      setSelectedId((current) => current ?? items[0]?.id ?? null);
    });
  }, [active, loadConversations]);

  useEffect(() => {
    if (!selectedId) {
      setMessages(null);
      return;
    }
    let cancelled = false;
    setMessages(null);
    conversations
      .listMessages(selectedId)
      .then((result) => {
        if (!cancelled) setMessages(result.items);
      })
      .catch((err) => {
        if (!cancelled) capture(err);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId, capture]);

  useEffect(() => {
    // Keep the newest message in view when the thread changes.
    const el = threadRef.current;
    if (el && typeof el.scrollTo === "function") {
      el.scrollTo({ top: el.scrollHeight });
    }
  }, [messages]);

  // ---- actions -------------------------------------------------------- //

  async function createConversation(title: string) {
    try {
      const created = await conversations.create(title);
      setConversationList((list) => [created, ...(list ?? [])]);
      setSelectedId(created.id);
      setCreating(false);
      setNewTitle("");
      clear();
    } catch (err) {
      capture(err);
    }
  }

  const detected = useMemo(
    () => extractExpressions(draft),
    [draft],
  );

  useEffect(() => {
    if (mode === "research" && !expressionsDirty) {
      setExpressions(detected.join("\n"));
    }
  }, [mode, detected, expressionsDirty]);

  async function sendNote() {
    if (!selectedId || !draft.trim() || sending) return;
    setSending(true);
    clear();
    try {
      const stored = await conversations.addMessage(selectedId, "user", draft.trim());
      setMessages((current) => [...(current ?? []), stored]);
      setDraft("");
    } catch (err) {
      capture(err);
    } finally {
      setSending(false);
    }
  }

  async function sendResearch() {
    if (!selectedId || !draft.trim() || sending || missionRunning) return;
    const exprList = expressions
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    if (exprList.length === 0) return;
    const question = draft.trim();
    const query = memoryQuery.trim().slice(0, 255);

    setSending(true);
    clear();
    try {
      // 1. Persist the user's question (real message API).
      const stored = await conversations.addMessage(selectedId, "user", question);
      setMessages((current) => [...(current ?? []), stored]);
      setDraft("");

      // 2. Run the real deterministic workflow.
      setMissionRunning(true);
      const mission = await missions.run("research_question", {
        question,
        expressions: exprList,
        cross_check: true,
        ...(query ? { memory_query: query } : {}),
      });
      setMissionRunning(false);

      // 3. Persist the result into the thread as a tool message.
      const persisted = await conversations.addMessage(
        selectedId,
        "tool",
        JSON.stringify(mission),
        { kind: "mission_result", mission_id: mission.mission_id },
      );
      setMessages((current) => [...(current ?? []), persisted]);
      setExpressions("");
      setExpressionsDirty(false);
      setMemoryQuery("");
    } catch (err) {
      setMissionRunning(false);
      // The question may already be stored while the mission failed — both
      // states are real and both are surfaced; nothing is retried silently.
      capture(err);
    } finally {
      setSending(false);
    }
  }

  const canSendResearch =
    mode === "research" &&
    draft.trim().length > 0 &&
    expressions
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean).length > 0;

  // ---- render ---------------------------------------------------------- //

  const selected = conversationList?.find((c) => c.id === selectedId) ?? null;

  return (
    <div className="content-inner" style={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <div className="convo-layout">
        <aside className="panel convo-list" aria-label="Conversations">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "var(--space-3) var(--space-3) var(--space-2)" }}>
            <span className="section-title" style={{ margin: 0 }}>Conversations</span>
            <button className="btn btn-sm" onClick={() => setCreating(true)}>
              + New
            </button>
          </div>
          <div className="convo-list-items">
            {conversationList === null ? (
              <Loading>Loading conversations…</Loading>
            ) : conversationList.length === 0 ? (
              <EmptyState
                title="No conversations yet"
                hint="Start one to keep a persistent, cross-device history."
              />
            ) : (
              conversationList.map((c) => (
                <button
                  key={c.id}
                  className={`convo-item ${c.id === selectedId ? "active" : ""}`}
                  onClick={() => setSelectedId(c.id)}
                  aria-current={c.id === selectedId ? "true" : undefined}
                >
                  <div className="convo-title">{c.title}</div>
                  <div className="convo-date">{relativeTime(c.updated_at)}</div>
                </button>
              ))
            )}
          </div>
        </aside>

        <section className="panel convo-main" aria-label="Conversation thread">
          {error ? (
            <div style={{ padding: "var(--space-3) var(--space-4) 0" }}>
              <ErrorBanner error={error} onRetry={() => void loadConversations()} />
            </div>
          ) : null}

          {!selectedId ? (
            <EmptyState
              title={conversationList?.length ? "Select a conversation" : "Begin a conversation"}
              hint="Create a conversation to start. Notes and research results persist to your account."
            />
          ) : (
            <>
              <div
                style={{
                  padding: "var(--space-4) var(--space-5) 0",
                  display: "flex",
                  alignItems: "baseline",
                  gap: "var(--space-3)",
                  flexWrap: "wrap",
                }}
              >
                <h2 style={{ overflowWrap: "anywhere" }}>{selected?.title ?? "…"}</h2>
                {selected ? (
                  <span className="faint">updated {formatTime(selected.updated_at)}</span>
                ) : null}
              </div>

              <div className="thread" ref={threadRef}>
                {messages === null ? (
                  <Loading>Loading messages…</Loading>
                ) : messages.length === 0 ? (
                  <EmptyState
                    title="Empty thread"
                    hint="Write a note, or switch to Research mode to run deterministic analysis."
                  />
                ) : (
                  messages.map((m) => {
                    const mission = parseMissionMessage(m);
                    if (mission) {
                      return (
                        <div className="msg" key={m.id}>
                          <div style={{ width: "100%" }}>
                            <MissionResultCard mission={mission} />
                          </div>
                        </div>
                      );
                    }
                    return (
                      <div className={`msg ${m.role === "user" ? "user" : ""}`} key={m.id}>
                        <div>
                          <div className="msg-role">
                            <span>{m.role === "user" ? "You" : m.role}</span>
                            <span className="msg-time">{formatTime(m.created_at)}</span>
                          </div>
                          <div className="msg-body">{m.content}</div>
                        </div>
                      </div>
                    );
                  })
                )}
                {missionRunning ? (
                  <div className="msg">
                    <div>
                      <div className="msg-role">research workflow</div>
                      <div className="msg-body" style={{ display: "flex", gap: "var(--space-3)", alignItems: "center" }}>
                        <span className="spinner" aria-hidden="true" />
                        Running research_question on the platform…
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>

              <div className="composer">
                <div className="composer-modes" role="group" aria-label="Composer mode">
                  <button
                    className="mode-toggle"
                    aria-pressed={mode === "note"}
                    onClick={() => setMode("note")}
                  >
                    Note
                  </button>
                  <button
                    className="mode-toggle"
                    aria-pressed={mode === "research"}
                    onClick={() => setMode("research")}
                  >
                    Research
                  </button>
                </div>

                {mode === "research" ? (
                  <div className="expr-preview">
                    <div className="section-title">Will run on the platform</div>
                    <label className="label" htmlFor="expr-input">
                      Expressions (one per line — deterministic math, evaluated server-side)
                    </label>
                    <textarea
                      id="expr-input"
                      className="textarea mono"
                      style={{ minHeight: 56 }}
                      value={expressions}
                      onChange={(e) => {
                        setExpressions(e.target.value);
                        setExpressionsDirty(true);
                      }}
                      placeholder={"e.g.\n100000 * 0.01\nsqrt(2)**2"}
                      spellCheck={false}
                    />
                    <label className="label" htmlFor="mem-input" style={{ marginTop: "var(--space-3)" }}>
                      Memory recall query (optional)
                    </label>
                    <input
                      id="mem-input"
                      className="input"
                      value={memoryQuery}
                      maxLength={255}
                      onChange={(e) => setMemoryQuery(e.target.value)}
                      placeholder="What should be recalled from your long-term memory?"
                    />
                  </div>
                ) : null}

                <div className="composer-row">
                  <textarea
                    className="textarea"
                    value={draft}
                    placeholder={
                      mode === "note"
                        ? "Write a note to your future self…"
                        : "Ask a research question. Arithmetic lines are detected as expressions — edit them above before running."
                    }
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                        e.preventDefault();
                        if (mode === "note") void sendNote();
                        else void sendResearch();
                      }
                    }}
                    aria-label="Message"
                    disabled={sending}
                  />
                  <button
                    className="btn btn-primary"
                    disabled={sending || !draft.trim() || (mode === "research" && !canSendResearch)}
                    onClick={() => (mode === "note" ? void sendNote() : void sendResearch())}
                  >
                    {sending ? <span className="spinner" aria-hidden="true" /> : null}
                    {mode === "note" ? "Save note" : "Run research"}
                  </button>
                </div>
                <p className="composer-note">
                  {mode === "note"
                    ? "Conversational AI replies are not connected yet — notes are saved to your history via the platform API."
                    : "Runs the real research_question workflow: deterministic math (cross-checked) and memory recall. Results are saved to this thread."}
                  {" "}⌘/Ctrl+Enter to send.
                </p>
              </div>
            </>
          )}
        </section>
      </div>

      {creating ? (
        <Modal
          title="New conversation"
          onClose={() => setCreating(false)}
          footer={
            <>
              <button className="btn" onClick={() => setCreating(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                disabled={!newTitle.trim()}
                onClick={() => void createConversation(newTitle.trim())}
              >
                Create
              </button>
            </>
          }
        >
          <div className="field">
            <label className="label" htmlFor="convo-title">
              Title
            </label>
            <input
              id="convo-title"
              className="input"
              value={newTitle}
              maxLength={255}
              onChange={(e) => setNewTitle(e.target.value)}
              placeholder="e.g. EURUSD research"
              autoFocus
            />
          </div>
        </Modal>
      ) : null}
    </div>
  );
}
