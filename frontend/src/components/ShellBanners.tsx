/**
 * ShellBanners — PWA + network state, honestly labelled (Mission 05 §5):
 * - offline: the app shell keeps working; DATA does not (nothing private is
 *   ever served from the service-worker cache — see public/sw.js).
 * - update available: the user decides when to reload; the new worker never
 *   takes over silently.
 */
import { useEffect, useState } from "react";
import { SW_OFFLINE_EVENT, SW_UPDATE_EVENT, applyPendingUpdate } from "@/pwa";

export function ShellBanners() {
  const [offline, setOffline] = useState(!navigator.onLine);
  const [updateReady, setUpdateReady] = useState(false);

  useEffect(() => {
    const onNetwork = (e: Event) =>
      setOffline(!(e as CustomEvent<{ online: boolean }>).detail.online);
    const onUpdate = () => setUpdateReady(true);
    window.addEventListener(SW_OFFLINE_EVENT, onNetwork);
    window.addEventListener(SW_UPDATE_EVENT, onUpdate);
    // Also react to raw browser events when the SW is not registered
    // (dev builds): same honest banner, no service worker involved.
    const rawOnline = () => setOffline(false);
    const rawOffline = () => setOffline(true);
    window.addEventListener("online", rawOnline);
    window.addEventListener("offline", rawOffline);
    return () => {
      window.removeEventListener(SW_OFFLINE_EVENT, onNetwork);
      window.removeEventListener(SW_UPDATE_EVENT, onUpdate);
      window.removeEventListener("online", rawOnline);
      window.removeEventListener("offline", rawOffline);
    };
  }, []);

  if (!offline && !updateReady) return null;

  return (
    <div
      style={{
        position: "fixed",
        bottom: "calc(var(--safe-area-bottom, 0px) + 12px)",
        left: "50%",
        transform: "translateX(-50%)",
        zIndex: 90,
        maxWidth: "min(92vw, 560px)",
        width: "max-content",
      }}
      aria-live="polite"
    >
      {offline ? (
        <div className="banner banner-warn" role="status" style={{ boxShadow: "var(--shadow-1)" }}>
          <div className="banner-body">
            <strong>Offline</strong>
            <div>
              The app shell keeps working from your device. Live data, sign-in
              and every action need a connection — nothing private is served
              from cache.
            </div>
          </div>
        </div>
      ) : null}
      {updateReady ? (
        <div className="banner banner-info" role="status" style={{ boxShadow: "var(--shadow-1)", marginTop: offline ? 8 : 0 }}>
          <div className="banner-body">
            <strong>A new version is ready.</strong>
            <button className="btn btn-sm" style={{ marginLeft: 8 }} onClick={applyPendingUpdate}>
              Reload to update
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
