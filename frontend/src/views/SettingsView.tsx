/**
 * Settings — account identity, active sessions (with revocation), API key
 * management and appearance preferences. Session and key data come from the
 * real auth endpoints; UI preferences are the only local data.
 */
import { useCallback, useEffect, useState } from "react";
import { auth } from "@/api/endpoints";
import type { ApiKeyOut, SessionOut } from "@/api/types";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Loading, Modal, formatTime, relativeTime } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";
import { usePreferences } from "@/state/preferences";

export function SettingsView() {
  const { whoami, signOut } = useSession();
  const { theme, motion, setTheme, setMotion } = usePreferences();
  const { error, capture, clear } = useApiError();
  const [sessions, setSessions] = useState<SessionOut[] | null>(null);
  const [keys, setKeys] = useState<ApiKeyOut[] | null>(null);
  const [confirmKey, setConfirmKey] = useState<ApiKeyOut | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [s, k] = await Promise.all([auth.listSessions(), auth.listApiKeys()]);
      setSessions(s);
      setKeys(k);
      clear();
    } catch (err) {
      capture(err);
    }
  }, [capture, clear]);

  useEffect(() => {
    void load();
  }, [load]);

  async function revokeKey(key: ApiKeyOut) {
    setBusy(true);
    try {
      await auth.revokeApiKey(key.key_id);
      setKeys((current) =>
        (current ?? []).map((k) =>
          k.key_id === key.key_id ? { ...k, revoked_at: new Date().toISOString() } : k,
        ),
      );
      setConfirmKey(null);
      clear();
    } catch (err) {
      capture(err);
      setConfirmKey(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>Settings</h1>
          <p>Account, sessions, credentials and appearance.</p>
        </div>
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void load()} />
        </div>
      ) : null}

      <div className="grid-2">
        <section className="panel panel-pad" aria-label="Account">
          <h3>Account</h3>
          <dl className="kv" style={{ marginTop: "var(--space-4)" }}>
            <dt>Username</dt>
            <dd>{whoami?.username ?? "—"}</dd>
            <dt>Role</dt>
            <dd>{whoami?.role ?? "—"}</dd>
            <dt>User id</dt>
            <dd className="mono">{whoami?.user_id ?? "—"}</dd>
            <dt>Permissions</dt>
            <dd className="mono" style={{ fontSize: "var(--text-xs)" }}>
              {whoami?.permissions.join(", ") ?? "—"}
            </dd>
            <dt>Credential</dt>
            <dd>{whoami ? `${whoami.via} token` : "—"}</dd>
          </dl>
          <p className="faint" style={{ marginTop: "var(--space-4)" }}>
            Cross-device history comes from your account on the server — sign
            in on another device with an API key to continue where you left
            off.
          </p>
          <button className="btn" onClick={() => void signOut()}>
            Sign out of this device
          </button>
        </section>

        <section className="panel panel-pad" aria-label="Appearance">
          <h3>Appearance</h3>
          <div className="field" style={{ marginTop: "var(--space-4)" }}>
            <label className="label" htmlFor="pref-theme">Theme</label>
            <select
              id="pref-theme"
              className="select"
              value={theme}
              onChange={(e) => setTheme(e.target.value as "dark" | "light")}
            >
              <option value="dark">Dark (default)</option>
              <option value="light">Light</option>
            </select>
          </div>
          <div className="field">
            <label className="label" htmlFor="pref-motion">Motion</label>
            <select
              id="pref-motion"
              className="select"
              value={motion}
              onChange={(e) => setMotion(e.target.value as "system" | "reduced")}
            >
              <option value="system">Follow system</option>
              <option value="reduced">Reduced</option>
            </select>
          </div>
          <p className="faint">
            Preferences are stored locally on this device only (localStorage) —
            never on the server.
          </p>
        </section>

        <section className="panel panel-pad" aria-label="Sessions">
          <h3>Active sessions</h3>
          <p className="faint" style={{ marginBottom: "var(--space-3)" }}>
            Interactive sessions minted from your API keys. Revoking one signs
            that device out immediately.
          </p>
          {sessions === null ? (
            <Loading>Loading sessions…</Loading>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Session</th>
                  <th>Created</th>
                  <th>Expires</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {sessions.map((s) => (
                  <tr key={s.id}>
                    <td className="mono">{s.id.slice(0, 14)}…</td>
                    <td>{relativeTime(s.created_at)}</td>
                    <td>{formatTime(s.expires_at)}</td>
                    <td>
                      {s.revoked_at ? (
                        <span className="chip chip-faint">revoked</span>
                      ) : new Date(s.expires_at) > new Date() ? (
                        <span className="chip chip-ok">active</span>
                      ) : (
                        <span className="chip chip-faint">expired</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <section className="panel panel-pad" aria-label="API keys">
          <h3>API keys</h3>
          <p className="faint" style={{ marginBottom: "var(--space-3)" }}>
            Keys minted for your account. New keys are issued by an
            administrator via the platform API; this app never displays
            secrets.
          </p>
          {keys === null ? (
            <Loading>Loading keys…</Loading>
          ) : keys.length === 0 ? (
            <p className="faint">No API keys on your account.</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Key</th>
                  <th>Label</th>
                  <th>Created</th>
                  <th>Last used</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {keys.map((k) => (
                  <tr key={k.id}>
                    <td className="mono">{k.key_id}</td>
                    <td>{k.label || "—"}</td>
                    <td>{relativeTime(k.created_at)}</td>
                    <td>{k.last_used_at ? relativeTime(k.last_used_at) : "never"}</td>
                    <td>
                      {k.revoked_at ? (
                        <span className="chip chip-danger">revoked</span>
                      ) : (
                        <span className="chip chip-ok">valid</span>
                      )}
                    </td>
                    <td>
                      {!k.revoked_at ? (
                        <button className="btn btn-sm btn-danger" onClick={() => setConfirmKey(k)}>
                          Revoke
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>

      {confirmKey ? (
        <Modal
          title="Revoke API key"
          onClose={() => setConfirmKey(null)}
          footer={
            <>
              <button className="btn" onClick={() => setConfirmKey(null)}>
                Cancel
              </button>
              <button
                className="btn btn-danger"
                disabled={busy}
                onClick={() => void revokeKey(confirmKey)}
              >
                {busy ? <span className="spinner" aria-hidden="true" /> : null}
                Revoke key
              </button>
            </>
          }
        >
          <p>
            Revoke key <span className="mono">{confirmKey.key_id}</span>
            {confirmKey.label ? ` (${confirmKey.label})` : ""}? Programs and
            devices using this key will immediately lose access. Sessions
            already minted from it stay valid until they expire or are
            revoked.
          </p>
        </Modal>
      ) : null}
    </div>
  );
}
