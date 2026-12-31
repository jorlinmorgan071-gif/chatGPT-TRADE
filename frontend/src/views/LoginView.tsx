/**
 * Login — the platform's real interactive path: exchange an API key for a
 * session. Google OIDC is not implemented in the platform (auth_identities
 * is reserved); there is deliberately no Google button.
 */
import { useState } from "react";
import { ApiError } from "@/api/client";
import { useSession } from "@/state/session";

export function LoginView() {
  const { signIn, expiredNotice } = useSession();
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!apiKey.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await signIn(apiKey);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err
          : new ApiError({ status: 0, code: "internal_error", message: "Sign-in failed." }),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <main className="panel login-card">
        <div className="login-brand">
          <div className="brand-mark" aria-hidden="true">M</div>
          <div>
            <span className="brand-name">Moneypulator</span>
            <span className="brand-sub">Trading intelligence workstation</span>
          </div>
        </div>
        <h1>Sign in</h1>
        <p className="login-sub">
          Sign in with your API key. It is exchanged for a revocable session —
          the key itself is never stored by this app.
        </p>

        {expiredNotice ? (
          <div className="banner banner-warn" role="status" style={{ marginBottom: "var(--space-4)" }}>
            <div className="banner-body">Your session ended — please sign in again.</div>
          </div>
        ) : null}

        {error ? (
          <div className="banner banner-danger" role="alert" style={{ marginBottom: "var(--space-4)" }}>
            <div className="banner-body">
              <strong>{error.userMessage()}</strong>
              {error.status === 401 ? (
                <div className="faint">
                  Check that the key is valid and has not been revoked.
                </div>
              ) : null}
              {error.traceId ? <span className="trace">trace {error.traceId}</span> : null}
            </div>
          </div>
        ) : null}

        <form onSubmit={onSubmit}>
          <div className="field">
            <label className="label" htmlFor="api-key">
              API key
            </label>
            <input
              id="api-key"
              className="input mono"
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder="mpk_…"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              disabled={busy}
              required
            />
          </div>
          <button
            className="btn btn-primary"
            type="submit"
            disabled={busy || !apiKey.trim()}
            style={{ width: "100%", justifyContent: "center" }}
          >
            {busy ? <span className="spinner" aria-hidden="true" /> : null}
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>

        <p className="faint" style={{ marginTop: "var(--space-5)", marginBottom: 0 }}>
          API keys are issued by your Moneypulator administrator
          (POST /api/v1/auth/api-keys). Sessions expire after 7 days.
        </p>
      </main>
    </div>
  );
}
