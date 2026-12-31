/**
 * AIStatus — one shared roster fetch for the whole conversation surface.
 *
 * ConversationView and the sidebar panels (roster, turn records) must never
 * disagree about AI availability, so the roster is loaded exactly once per
 * mount by this provider and consumed via context. Honesty rules mirror the
 * backend: `free_tier` is a hard gate (paid models are never eligible) and
 * provider_status is the platform's own live state, never assumed.
 */
import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { ai, type AIModel } from "@/api/ai";

export interface AIStatus {
  models: AIModel[] | null;
  error: string | null;
  usable: AIModel[];
  aiAvailable: boolean;
}

const AIStatusContext = createContext<AIStatus | null>(null);

export function AIStatusProvider({ children }: { children: ReactNode }) {
  const [models, setModels] = useState<AIModel[] | null>(null);
  const [error, setError] = useState<string | null>(null);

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
  }, []);

  const usable = useMemo(
    () => (models ?? []).filter((m) => m.free_tier && m.provider_status === "operational"),
    [models],
  );

  const value = useMemo(
    () => ({ models, error, usable, aiAvailable: usable.length > 0 }),
    [models, error, usable],
  );

  return <AIStatusContext.Provider value={value}>{children}</AIStatusContext.Provider>;
}

export function useAIStatus(): AIStatus {
  const ctx = useContext(AIStatusContext);
  if (!ctx) throw new Error("useAIStatus must be used inside AIStatusProvider");
  return ctx;
}
