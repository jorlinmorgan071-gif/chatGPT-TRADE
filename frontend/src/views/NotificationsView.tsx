/**
 * Notifications — the platform creates these on mission completion and risk
 * limits; this view lists your own and marks them read, through the API.
 */
import { useCallback, useEffect, useState } from "react";
import { notifications as notifApi } from "@/api/endpoints";
import type { Notification } from "@/api/types";
import { ErrorBanner } from "@/components/ErrorBanner";
import { EmptyState, Loading, relativeTime } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";

const KIND_ICONS: Record<string, string> = {
  mission_completed: "◎",
  risk_limit: "⚠",
};

export function NotificationsView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [list, setList] = useState<Notification[] | null>(null);
  const [markingId, setMarkingId] = useState<string | null>(null);

  const active = stage === "active";

  const load = useCallback(async () => {
    try {
      const result = await notifApi.list(100);
      setList(result.items);
      clear();
    } catch (err) {
      capture(err);
    }
  }, [capture, clear]);

  useEffect(() => {
    if (active) void load();
  }, [active, load]);

  async function markRead(id: string) {
    setMarkingId(id);
    try {
      await notifApi.markRead(id);
      // Server confirmed — refresh timestamps from the source of truth.
      await load();
    } catch (err) {
      capture(err);
    } finally {
      setMarkingId(null);
    }
  }

  const unread = (list ?? []).filter((n) => n.read_at === null).length;

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>Alerts</h1>
          <p>
            Platform notifications — mission completions and risk events.
            This list refreshes on load and every 30 seconds while the app is
            open (polling, not streaming).
          </p>
        </div>
        {unread > 0 ? (
          <span className="chip chip-accent">{unread} unread</span>
        ) : null}
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void load()} />
        </div>
      ) : null}

      {list === null ? (
        <Loading>Loading notifications…</Loading>
      ) : list.length === 0 ? (
        <EmptyState
          title="No notifications"
          hint="You'll be alerted here when missions complete or risk limits are reached."
        />
      ) : (
        <div className="panel">
          {list.map((n) => (
            <div key={n.id} className={`notif ${n.read_at ? "" : "unread"}`}>
              <div className="notif-icon" aria-hidden="true">
                {KIND_ICONS[n.kind] ?? "◔"}
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="notif-title">{n.title}</div>
                <div className="faint" style={{ overflowWrap: "anywhere" }}>{n.body}</div>
                <div className="notif-meta">
                  {n.kind} · {relativeTime(n.created_at)}
                  {n.read_at ? ` · read ${relativeTime(n.read_at)}` : ""}
                </div>
              </div>
              {!n.read_at ? (
                <button
                  className="btn btn-sm"
                  disabled={markingId === n.id}
                  onClick={() => void markRead(n.id)}
                >
                  {markingId === n.id ? <span className="spinner" aria-hidden="true" /> : null}
                  Mark read
                </button>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
