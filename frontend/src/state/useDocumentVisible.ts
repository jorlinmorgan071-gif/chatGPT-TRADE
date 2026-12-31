/**
 * useDocumentVisible — tracks document visibility (battery-aware polling).
 *
 * Polling loops use this to suspend work while the tab is in the
 * background: no server load, no radio wake-ups, honest UX. The platform
 * has no streaming/subscription transport, so polling is the only refresh
 * mechanism — pausing it when hidden is the correct mobile behaviour.
 */
import { useEffect, useState } from "react";

export function useDocumentVisible(): boolean {
  const [visible, setVisible] = useState(() =>
    typeof document === "undefined" ? true : document.visibilityState === "visible",
  );

  useEffect(() => {
    const onChange = () => setVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", onChange);
    return () => document.removeEventListener("visibilitychange", onChange);
  }, []);

  return visible;
}
