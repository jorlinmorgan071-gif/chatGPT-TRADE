/**
 * Unread-notification badge. Polls GET /api/v1/notifications every 30s
 * (honestly polling — the platform has no push channel yet). Failures are
 * silent here because the Notifications view surfaces them properly.
 */
import { useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { notifications } from "@/api/endpoints";
import { useSession } from "./session";
import { useDocumentVisible } from "./useDocumentVisible";

const POLL_MS = 30_000;

let cachedCount = 0;

export function useUnreadNotifications(): number {
  const { stage } = useSession();
  const [count, setCount] = useState(cachedCount);
  // Battery-aware: suspend polling while the tab is hidden.
  const visible = useDocumentVisible();

  useEffect(() => {
    if (stage !== "active" || !visible) return;
    let cancelled = false;

    async function refresh() {
      try {
        const result = await notifications.list(50);
        if (!cancelled) {
          const unread = result.items.filter((n) => n.read_at === null).length;
          cachedCount = unread;
          setCount(unread);
        }
      } catch (err) {
        if (err instanceof ApiError && err.isUnauthenticated) {
          // Session expiry is handled centrally by whoever sees it first;
          // the badge simply stops updating.
        }
      }
    }

    void refresh();
    const id = setInterval(refresh, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [stage, visible]);

  return count;
}
