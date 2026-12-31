/**
 * Session state — the single source of authentication truth for the UI.
 *
 * Credential policy (documented in frontend/README.md):
 * - The API key (mpk_…) is used exactly once, in memory, to mint a session;
 *   it is never persisted anywhere.
 * - The session token (mps_…) lives in sessionStorage so a reload keeps the
 *   session (history restore after refresh works) while closing the tab
 *   drops it. It is a revocable, expiring credential — `DELETE /auth/sessions`
 *   kills it server-side on sign-out.
 * - UI preferences (theme, motion) are the only data in localStorage.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ApiError, setTokenProvider } from "@/api/client";
import { auth, loginWithApiKey } from "@/api/endpoints";
import type { WhoAmI } from "@/api/types";

const TOKEN_KEY = "moneypulator.session.token";
const SESSION_ID_KEY = "moneypulator.session.id";

export type SessionStage =
  | "booting" // checking for a stored session
  | "anonymous" // no valid session — login screen
  | "active" // signed in
  | "signing-out";

export interface SessionState {
  stage: SessionStage;
  whoami: WhoAmI | null;
  /** Set when the session ended server-side (401) rather than by the user. */
  expiredNotice: boolean;
  signIn: (apiKey: string) => Promise<void>;
  signOut: () => Promise<void>;
  /** Called by views when an ApiError resolves as 401 — centralised expiry. */
  reportUnauthenticated: () => void;
}

const SessionContext = createContext<SessionState | null>(null);

function readStoredToken(): { token: string; sessionId: string } | null {
  try {
    const token = sessionStorage.getItem(TOKEN_KEY);
    const sessionId = sessionStorage.getItem(SESSION_ID_KEY);
    if (token && sessionId) return { token, sessionId };
  } catch {
    // sessionStorage unavailable (privacy mode) — session-per-mount only.
  }
  return null;
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [stage, setStage] = useState<SessionStage>("booting");
  const [whoami, setWhoami] = useState<WhoAmI | null>(null);
  const [expiredNotice, setExpiredNotice] = useState(false);
  const sessionRef = useRef<{ token: string; sessionId: string } | null>(readStoredToken());

  // Wire the API client to the current token without re-registering on
  // every render.
  const tokenRef = useRef<string | null>(sessionRef.current?.token ?? null);
  useEffect(() => {
    setTokenProvider(() => tokenRef.current);
    return () => setTokenProvider(() => null);
  }, []);

  const clearSession = useCallback(() => {
    sessionRef.current = null;
    tokenRef.current = null;
    setWhoami(null);
    try {
      sessionStorage.removeItem(TOKEN_KEY);
      sessionStorage.removeItem(SESSION_ID_KEY);
    } catch {
      /* non-persistent mode: nothing stored */
    }
  }, []);

  // Boot: hydrate a stored session, if any.
  useEffect(() => {
    let cancelled = false;
    const stored = sessionRef.current;
    if (!stored) {
      setStage("anonymous");
      return;
    }
    tokenRef.current = stored.token;
    auth
      .whoami()
      .then((me) => {
        if (cancelled) return;
        setWhoami(me);
        setStage("active");
      })
      .catch(() => {
        if (cancelled) return;
        clearSession();
        setStage("anonymous");
      });
    return () => {
      cancelled = true;
    };
  }, [clearSession]);

  const signIn = useCallback(
    async (apiKey: string) => {
      const created = await loginWithApiKey(apiKey);
      sessionRef.current = { token: created.token, sessionId: created.session_id };
      tokenRef.current = created.token;
      try {
        sessionStorage.setItem(TOKEN_KEY, created.token);
        sessionStorage.setItem(SESSION_ID_KEY, created.session_id);
      } catch {
        /* non-persistent mode */
      }
      const me = await auth.whoami();
      setWhoami(me);
      setExpiredNotice(false);
      setStage("active");
    },
    [],
  );

  const signOut = useCallback(async () => {
    setStage("signing-out");
    const current = sessionRef.current;
    if (current) {
      // Server-side revocation first; a network failure still signs out
      // locally, but we surface nothing fake — the token is dropped either way.
      try {
        await auth.revokeSession(current.sessionId);
      } catch (err) {
        if (!(err instanceof ApiError) || err.code !== "network_error") {
          // Revoke may have raced expiry — 404/401 both mean "no valid session
          // server-side", which is the desired end state. Other errors are
          // logged for the operator; local sign-out proceeds.
          if (import.meta.env.DEV) console.warn("session revoke failed", err);
        }
      }
    }
    clearSession();
    setStage("anonymous");
  }, [clearSession]);

  const reportUnauthenticated = useCallback(() => {
    clearSession();
    setExpiredNotice(true);
    setStage("anonymous");
  }, [clearSession]);

  const value = useMemo<SessionState>(
    () => ({ stage, whoami, expiredNotice, signIn, signOut, reportUnauthenticated }),
    [stage, whoami, expiredNotice, signIn, signOut, reportUnauthenticated],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionState {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside <SessionProvider>");
  return ctx;
}

/**
 * Error boundary hook for views: converts ApiError into a renderable state
 * and routes 401s to the central session-expiry flow.
 */
export function useApiError(): {
  error: ApiError | null;
  capture: (err: unknown) => void;
  clear: () => void;
} {
  const { reportUnauthenticated } = useSession();
  const [error, setError] = useState<ApiError | null>(null);
  const capture = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError) {
        if (err.isUnauthenticated) {
          reportUnauthenticated();
          return;
        }
        setError(err);
      } else if (err instanceof DOMException && err.name === "AbortError") {
        return; // deliberate cancel — not an error state
      } else {
        setError(
          new ApiError({
            status: 0,
            code: "internal_error",
            message: err instanceof Error ? err.message : "Unexpected client error.",
          }),
        );
      }
    },
    [reportUnauthenticated],
  );
  // `clear` must be referentially stable: views put it in useCallback/useEffect
  // dependencies, and an unstable identity would retrigger their load effects
  // on every render.
  const clear = useCallback(() => setError(null), []);
  return { error, capture, clear };
}
