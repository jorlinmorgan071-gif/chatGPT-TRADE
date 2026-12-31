/**
 * PWA registration + update lifecycle (Mission 05 §5).
 *
 * - Registers only in a PRODUCTION build (the dev server's HMR and the SW
 *   would fight each other; dev stays unregistered).
 * - When a new worker is installed, the app is told via a DOM event and
 *   shows an explicit "update available" banner — the new worker takes
 *   over ONLY when the user reloads (SKIP_WAITING is user-consented,
 *   never silent).
 * - Offline state is surfaced as a DOM event the shell banner listens to;
 *   the service worker never caches private data (see public/sw.js).
 */

const UPDATE_EVENT = "morgaen:sw-update";
const OFFLINE_EVENT = "morgaen:network";

export const SW_UPDATE_EVENT = UPDATE_EVENT;
export const SW_OFFLINE_EVENT = OFFLINE_EVENT;

export function emitNetworkState(): void {
  window.dispatchEvent(
    new CustomEvent(OFFLINE_EVENT, { detail: { online: navigator.onLine } }),
  );
}

export function registerServiceWorker(): void {
  if (!("serviceWorker" in navigator)) return;
  // Dev builds stay unregistered (HMR conflicts; nothing is "installed").
  if (!import.meta.env.PROD) return;

  window.addEventListener("online", emitNetworkState);
  window.addEventListener("offline", emitNetworkState);
  emitNetworkState();

  void navigator.serviceWorker.register("/sw.js").then((registration) => {
    // A worker may already be waiting (update downloaded on a past visit).
    if (registration.waiting) {
      window.dispatchEvent(new CustomEvent(UPDATE_EVENT));
    }
    registration.addEventListener("updatefound", () => {
      const installing = registration.installing;
      if (!installing) return;
      installing.addEventListener("statechange", () => {
        if (installing.state === "installed" && navigator.serviceWorker.controller) {
          // New version installed and waiting — tell the app, ask the user.
          window.dispatchEvent(new CustomEvent(UPDATE_EVENT));
        }
      });
    });
  });
  // When the (user-consented) waiting worker takes over, reload once.
  // A controller change from a FIRST install (clients.claim) is not a
  // user-consented update — no reload, no context-destroying navigation.
  let reloading = false;
  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (reloading || !userAppliedUpdate) return;
    reloading = true;
    window.location.reload();
  });
}

/** Set when the user clicked reload — only then may a controller change
 *  trigger a page reload (a first-install clients.claim() must not). */
let userAppliedUpdate = false;

/** Called by the update banner's reload button — the user's explicit consent. */
export function applyPendingUpdate(): void {
  userAppliedUpdate = true;
  void navigator.serviceWorker.getRegistration().then((registration) => {
    registration?.waiting?.postMessage({ type: "SKIP_WAITING" });
  });
}
