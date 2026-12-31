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
import { AgentsPanel } from "@/components/AgentsPanel";
import { InferenceNotice } from "@/components/InferenceNotice";
import { MissionResultCard } from "@/components/MissionCard";
import { ResearchResultCard } from "@/components/ResearchResultCard";
import {
  market,
  runStrategyResearch,
  strategy as strategyApi,
  type StrategyResearchMission,
} from "@/api/endpoints";
import { TIMEFRAMES, type StrategyDescriptor } from "@/api/types";
import { ErrorBanner } from "@/components/ErrorBanner";
import { EmptyState, Loading, Modal, formatTime, relativeTime } from "@/components/ui";
import { ApiError } from "@/api/client";
import { useApiError, useSession } from "@/state/session";

type ComposerMode = "note" | "research" | "strategy";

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

function parseStrategyMissionMessage(m: Message): StrategyResearchMission | null {
  if (m.role !== "tool" || m.metadata?.kind !== "strategy_mission") return null;
  try {
    return JSON.parse(m.content) as StrategyResearchMission;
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
  // Strategy mode: catalog + compact form + running state.
  const [catalog, setCatalog] = useState<StrategyDescriptor[] | null>(null);
  const [stratKind, setStratKind] = useState("");
  const [stratSymbol, setStratSymbol] = useState("BTCUSDT");
  const [stratTimeframe, setStratTimeframe] = useState("1h");
  const [strategyRunning, setStrategyRunning] = useState(false);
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

  // Strategy catalog for the strategy composer mode (real strategy.list).
  useEffect(() => {
    if (!active || catalog !== null) return;
    strategyApi
      .catalog()
      .then((result) => {
        setCatalog(result.output.strategies);
        setStratKind((k) => k || result.output.strategies[0]?.kind || "");
      })
      .catch(() => {
        // Surfaced when the user actually tries to run a strategy mission.
      });
  }, [active, catalog]);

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

  /** Strategy mode: fetch real candles, run the real strategy_research
   *  workflow, persist both question and result into the thread. */
  async function sendStrategy() {
    if (!selectedId || !draft.trim() || sending || strategyRunning) return;
    if (!stratKind) return;
    const question = draft.trim();
    setSending(true);
    setStrategyRunning(true);
    clear();
    try {
      const stored = await conversations.addMessage(selectedId, "user", question);
      setMessages((current) => [...(current ?? []), stored]);
      setDraft("");

      const candleResult = await market.candles(stratSymbol.trim(), stratTimeframe, 120);
      const completed = candleResult.output.candles.filter((c) => c.complete);
      if (completed.length < 2) {
        throw new ApiError({
          status: 422,
          code: "validation_failed",
          message: "The provider returned fewer than 2 completed candles.",
        });
      }
      const mission = await runStrategyResearch({
        kind: stratKind,
        candles: completed.slice(-400).map((c) => ({
          opened_at: c.opened_at,
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
          volume: c.volume,
          complete: c.complete,
        })),
        instrument: {
          symbol: stratSymbol.trim(),
          asset_class: "crypto",
          base: null,
          quote: null,
          contract_size: "1",
          tick_size: "0.01",
          pip_size: "0.01",
          lot_step: "0.00001",
          min_volume: "0.00001",
          max_volume: "1000",
          price_precision: 2,
          volume_precision: 5,
          account_currency: "USDT",
          quote_to_account_rate: null,
        },
        cross_check: true,
      });
      const persisted = await conversations.addMessage(
        selectedId,
        "tool",
        JSON.stringify(mission),
        { kind: "strategy_mission", mission_id: mission.mission_id },
      );
      setMessages((current) => [...(current ?? []), persisted]);
    } catch (err) {
      // The question may already be stored while the fetch/mission failed —
      // both states are real; the error is surfaced, nothing retried silently.
      capture(err);
    } finally {
      setStrategyRunning(false);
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
          <AgentsPanel />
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
                  <div>
                    <EmptyState
                      title="Empty thread"
                      hint="Write a note, or switch to Math / Strategy mode to run deterministic research."
                    />
                    <InferenceNotice />
                  </div>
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
                    const strategyMission = parseStrategyMissionMessage(m);
                    if (strategyMission) {
                      return (
                        <div className="msg" key={m.id}>
                          <div style={{ width: "100%" }}>
                            <ResearchResultCard mission={strategyMission} />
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
                {strategyRunning ? (
                  <div className="msg">
                    <div>
                      <div className="msg-role">strategy research workflow</div>
                      <div className="msg-body" style={{ display: "flex", gap: "var(--space-3)", alignItems: "center" }}>
                        <span className="spinner" aria-hidden="true" />
                        Fetching candles and running strategy_research on the platform…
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
                    Math
                  </button>
                  <button
                    className="mode-toggle"
                    aria-pressed={mode === "strategy"}
                    onClick={() => setMode("strategy")}
                  >
                    Strategy
                  </button>
                </div>

                {mode === "strategy" ? (
                  <div className="expr-preview">
                    <div className="section-title">Will run on the platform</div>
                    <div className="market-controls" style={{ marginBottom: 0 }}>
                      <div className="field" style={{ minWidth: 200 }}>
                        <label className="label" htmlFor="strat-kind">Strategy</label>
                        <select
                          id="strat-kind"
                          className="select"
                          value={stratKind}
                          onChange={(e) => setStratKind(e.target.value)}
                        >
                          {(catalog ?? []).map((c) => (
                            <option key={c.kind} value={c.kind}>
                              {c.name} ({c.kind})
                            </option>
                          ))}
                        </select>
                      </div>
                      <div className="field">
                        <label className="label" htmlFor="strat-symbol">Instrument</label>
                        <input
                          id="strat-symbol"
                          className="input mono"
                          value={stratSymbol}
                          maxLength={32}
                          onChange={(e) => setStratSymbol(e.target.value.toUpperCase())}
                        />
                      </div>
                      <div className="field">
                        <label className="label" htmlFor="strat-tf">Timeframe</label>
                        <select
                          id="strat-tf"
                          className="select"
                          value={stratTimeframe}
                          onChange={(e) => setStratTimeframe(e.target.value)}
                        >
                          {TIMEFRAMES.map((tf) => (
                            <option key={tf} value={tf}>{tf}</option>
                          ))}
                        </select>
                      </div>
                    </div>
                    <p className="composer-note" style={{ marginTop: "var(--space-2)" }}>
                      Fetches real candles via the platform provider, then runs the
                      deterministic strategy_research mission (signal + backtest,
                      cross-checked). Analysis only — never an order.
                    </p>
                  </div>
                ) : null}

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
                        : mode === "strategy"
                          ? "Ask a research question — it is saved with the strategy result."
                          : "Ask a research question. Arithmetic lines are detected as expressions — edit them above before running."
                    }
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                        e.preventDefault();
                        if (mode === "note") void sendNote();
                        else if (mode === "strategy") void sendStrategy();
                        else void sendResearch();
                      }
                    }}
                    aria-label="Message"
                    disabled={sending}
                  />
                  <button
                    className="btn btn-primary"
                    disabled={
                      sending ||
                      !draft.trim() ||
                      (mode === "research" && !canSendResearch) ||
                      (mode === "strategy" && !stratKind)
                    }
                    onClick={() =>
                      mode === "note"
                        ? void sendNote()
                        : mode === "strategy"
                          ? void sendStrategy()
                          : void sendResearch()
                    }
                  >
                    {sending ? <span className="spinner" aria-hidden="true" /> : null}
                    {mode === "note" ? "Save note" : "Run research"}
                  </button>
                </div>
                <p className="composer-note" style={{ display: "flex", gap: "var(--space-3)", alignItems: "center", flexWrap: "wrap" }}>
                  <InferenceNotice compact />
                  <span>
                  {mode === "note"
                    ? "Conversational AI replies are not connected yet — notes are saved to your history via the platform API."
                    : mode === "strategy"
                      ? "Runs the real strategy_research workflow on fetched candles: deterministic signal + backtest. Results are saved to this thread."
                      : "Runs the real research_question workflow: deterministic math (cross-checked) and memory recall. Results are saved to this thread."}
                  {" "}⌘/Ctrl+Enter to send.
                  </span>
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
