/**
 * AIStatus — one shared roster fetch for the whole conversation surface.
 *
 * ConversationView and the sidebar panels (roster, turn records) must never
 * disagree about AI availability, so the roster is loaded exactly once per
 * mount by this provider and consumed via context. Honesty rules mirror the
 * backend: `free_tier` is a hard gate (paid models are never eligible) and
 * the LIVE routability is the platform's own five-state governance view
 * (reachable = provider operational AND circuit closed — exactly what the
 * backend router requires before routing a turn, 99cf7e1).
 */
import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { ai, modelRoutingState, type AIModel } from "@/api/ai";

export interface AIStatus {
  models: AIModel[] | null;
  error: string | null;
  usable: AIModel[];
  aiAvailable: boolean;
  /** Free models that are configured but NOT routable right now (degraded,
   *  unavailable, unconfigured) — for the honest "blocked" message, which
   *  is distinct from "no free model exists" and from "unknown". */
  blockedFree: AIModel[];
  /** Re-fetch the roster on demand — e.g. after a turn failure, so the
   *  governance chips show the platform's LIVE state (a circuit opened by
   *  real failures flips the model to degraded). */
  refresh: () => void;
}

const AIStatusContext = createContext<AIStatus | null>(null);

export function AIStatusProvider({ children }: { children: ReactNode }) {
  const [models, setModels] = useState<AIModel[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadCount, setReloadCount] = useState(0);

  useEffect(() => {
    let cancelled = false;
    ai
      .models()
      .then((list) => {
        if (!cancelled) setModels(Array.isArray(list) ? list : []);
      })
      .catch((err) => {
        if (!cancelled)
          setError(err instanceof Error ? err.message : "roster unavailable");
      });
    return () => {
      cancelled = true;
    };
  }, [reloadCount]);

  const { usable, blockedFree } = useMemo(() => {
    const free = (models ?? []).filter((m) => m.free_tier);
    return {
      usable: free.filter((m) => modelRoutingState(m) === "reachable"),
      blockedFree: free.filter((m) => modelRoutingState(m) !== "reachable"),
    };
  }, [models]);

  const value = useMemo(
    () => ({
      models,
      error,
      usable,
      aiAvailable: usable.length > 0,
      blockedFree,
      refresh: () => setReloadCount((n) => n + 1),
    }),
    [models, error, usable, blockedFree],
  );

  return <AIStatusContext.Provider value={value}>{children}</AIStatusContext.Provider>;
}

export function useAIStatus(): AIStatus {
  const ctx = useContext(AIStatusContext);
  if (!ctx) throw new Error("useAIStatus must be used inside AIStatusProvider");
  return ctx;
}
