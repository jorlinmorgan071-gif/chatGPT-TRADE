/**
 * UI preferences — the ONLY data persisted to localStorage (non-sensitive).
 * Theme defaults to dark; motion preference follows the OS by default.
 */

import { useEffect, useState } from "react";

export type Theme = "dark" | "light";
export type MotionPref = "system" | "reduced";

const THEME_KEY = "moneypulator.ui.theme";
const MOTION_KEY = "moneypulator.ui.motion";

function readPref<T extends string>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    if (v === "dark" || v === "light" || v === "system" || v === "reduced") return v as T;
  } catch {
    /* storage unavailable */
  }
  return fallback;
}

export function usePreferences(): {
  theme: Theme;
  motion: MotionPref;
  setTheme: (t: Theme) => void;
  setMotion: (m: MotionPref) => void;
} {
  const [theme, setThemeState] = useState<Theme>(() => readPref(THEME_KEY, "dark"));
  const [motion, setMotionState] = useState<MotionPref>(() => readPref(MOTION_KEY, "system"));

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      /* ignore */
    }
  }, [theme]);

  useEffect(() => {
    if (motion === "reduced") {
      document.documentElement.dataset.motion = "reduced";
    } else {
      delete document.documentElement.dataset.motion;
    }
    try {
      localStorage.setItem(MOTION_KEY, motion);
    } catch {
      /* ignore */
    }
  }, [motion]);

  return {
    theme,
    motion,
    setTheme: setThemeState,
    setMotion: setMotionState,
  };
}
