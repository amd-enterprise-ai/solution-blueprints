// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { createContext, useContext, useState } from "react";
import type { ReactNode } from "react";

export type Theme = "dark" | "light";

const STORAGE_KEY = "clinical-diagnostic-assistant:theme";
const DEFAULT_THEME: Theme = "dark";

interface ThemeContextValue {
  theme: Theme;
  toggleTheme: () => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

/** Falls back to dark (the app's default) if localStorage is unavailable,
 * empty, or holds anything other than the literal string "light". */
function loadTheme(): Theme {
  try {
    return localStorage.getItem(STORAGE_KEY) === "light" ? "light" : DEFAULT_THEME;
  } catch {
    return DEFAULT_THEME;
  }
}

function saveTheme(theme: Theme): void {
  try {
    localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    /* ignore */
  }
}

function applyTheme(theme: Theme): void {
  document.documentElement.setAttribute("data-theme", theme);
}

/** Wraps the app once, at the root. Reflects the current theme onto
 * `<html data-theme>` so index.css's [data-theme="light"] override block
 * applies -- a plain DOM attribute rather than per-component props, since
 * every component's CSS module needs it, not just ones that read it in JS.
 *
 * The attribute is set synchronously here (in the lazy initializer and in
 * the toggle updater) rather than via useEffect: an effect runs after the
 * whole tree has already re-rendered and committed, so a component that
 * reads the theme off the DOM during render (DiagnosisGraph's canvas colors,
 * via getComputedStyle) would still see the OLD attribute on the very render
 * that's supposed to reflect the new theme. setAttribute is idempotent, so
 * this is safe under Strict Mode's double-invocation of updaters. */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState<Theme>(() => {
    const initial = loadTheme();
    applyTheme(initial);
    return initial;
  });

  function toggleTheme() {
    setTheme((prev) => {
      const next: Theme = prev === "dark" ? "light" : "dark";
      applyTheme(next);
      saveTheme(next);
      return next;
    });
  }

  return <ThemeContext.Provider value={{ theme, toggleTheme }}>{children}</ThemeContext.Provider>;
}

/** Only needed by components that draw colors outside CSS (DiagnosisGraph's
 * <canvas>) or that render the toggle control itself (Header) -- everything
 * else stays theme-correct automatically via CSS variables.
 * Colocated with ThemeProvider/ThemeContext deliberately -- one Context plus
 * its Provider plus its hook is one concern; splitting into a separate file
 * only costs an extra import at every call site with no runtime benefit
 * (Fast Refresh losing local state on edits here is a dev-only inconvenience). */
// eslint-disable-next-line react-refresh/only-export-components
export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used within a ThemeProvider");
  return ctx;
}
