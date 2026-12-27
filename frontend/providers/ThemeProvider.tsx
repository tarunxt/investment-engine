"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useSession } from "next-auth/react";
import { apiService } from "@/services/api";
import { ThemeProfileContext } from "./ThemeProfileContext";
import {
  applyThemePreference,
  getStoredThemePreference,
  isThemePreference,
  persistThemePreference,
  resolveLoadedThemePreference,
  THEME_CHANGED_EVENT,
  THEME_STORAGE_KEY,
  type ThemePreference,
} from "@/lib/theme";

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const { status, data: session } = useSession();
  const userId = session?.user?.id;
  const [writable, setWritable] = useState<boolean | undefined>(undefined);
  const [preference, setPreference] = useState<ThemePreference>(() => getStoredThemePreference() ?? "light");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const revision = useRef(0);
  const scope = useRef(0);
  const inFlight = useRef(false);
  const failedWrite = useRef(false);

  const apply = useCallback((theme: ThemePreference) => {
    setPreference(theme);
    persistThemePreference(theme);
    applyThemePreference(theme);
  }, []);

  useEffect(() => { applyThemePreference(preference); }, [preference]);

  useEffect(() => {
    const generation = ++scope.current;
    let cancelled = false;
    let reading = false;
    inFlight.current = false;
    failedWrite.current = false;
    setWritable(undefined);
    setSaving(false);
    setError(null);

    const storedTheme = getStoredThemePreference();
    if (storedTheme) applyThemePreference(storedTheme);
    if (status !== "authenticated") return () => { cancelled = true; };

    async function loadServerTheme() {
      if (reading || inFlight.current) return;
      reading = true;
      const startedAt = revision.current;
      const storedAtRequest = getStoredThemePreference();
      try {
        const profile = await apiService.getProfile();
        if (cancelled || scope.current !== generation) return;
        // Never treat general profile capability as a theme-only permission.
        const themeWritable = profile.theme_writable === true;
        setWritable(themeWritable);
        // A slow profile read must not overwrite a newer explicit selection.
        if (startedAt !== revision.current || inFlight.current || failedWrite.current) return;
        const next = resolveLoadedThemePreference(
          profile.theme_preference, themeWritable, storedAtRequest, getStoredThemePreference(),
        );
        if (next) apply(next);
      } catch (err) {
        if (!cancelled && scope.current === generation) {
          // A failed refresh is not a policy denial; allow a deliberate
          // theme-only retry. The endpoint itself enforces authentication.
          setWritable(undefined);
          console.warn("Failed to load account theme preference:", err);
        }
      } finally {
        reading = false;
      }
    }

    // Pull the account preference on sign-in/reload and when returning to a
    // device. No periodic polling, provider calls or general profile writes.
    void loadServerTheme();
    const handleFocus = () => { if (!document.hidden) void loadServerTheme(); };
    window.addEventListener("focus", handleFocus);
    document.addEventListener("visibilitychange", handleFocus);
    return () => {
      cancelled = true;
      window.removeEventListener("focus", handleFocus);
      document.removeEventListener("visibilitychange", handleFocus);
    };
  }, [status, userId, apply]);

  const selectTheme = useCallback(async (next: ThemePreference) => {
    if (inFlight.current) return;
    const generation = scope.current;
    ++revision.current;
    failedWrite.current = false;
    setError(null);
    apply(next);
    if (status !== "authenticated" || writable === false) return;

    inFlight.current = true;
    setSaving(true);
    try {
      // Dedicated exact owner-only preference route; never fall back to
      // general profile PUT, including during mixed-version rollout.
      const result = await apiService.updateThemePreference(next);
      if (result?.theme_preference !== next) throw new Error("Account did not confirm the selected theme.");
      if (scope.current === generation) setWritable(true);
    } catch (err) {
      if (scope.current === generation) {
        failedWrite.current = true;
        setError("Theme saved on this browser. Account sync failed; select the theme again to retry.");
        console.warn("Failed to sync account theme preference:", err);
      }
    } finally {
      if (scope.current === generation) {
        inFlight.current = false;
        setSaving(false);
      }
    }
  }, [apply, status, writable]);

  useEffect(() => {
    const handleThemeChanged = (event: Event) => {
      const next = event instanceof CustomEvent ? event.detail : getStoredThemePreference();
      if (isThemePreference(next)) {
        setPreference(next);
        applyThemePreference(next);
      }
    };
    const handleStorage = (event: StorageEvent) => {
      if (event.key !== null && event.key !== THEME_STORAGE_KEY) return;
      const stored = getStoredThemePreference();
      if (stored) {
        setPreference(stored);
        applyThemePreference(stored);
      }
    };
    const mediaQuery = window.matchMedia("(prefers-color-scheme: dark)");
    const handleSystemThemeChanged = () => {
      if (preference === "system") applyThemePreference("system");
    };
    window.addEventListener(THEME_CHANGED_EVENT, handleThemeChanged);
    window.addEventListener("storage", handleStorage);
    mediaQuery.addEventListener("change", handleSystemThemeChanged);
    return () => {
      window.removeEventListener(THEME_CHANGED_EVENT, handleThemeChanged);
      window.removeEventListener("storage", handleStorage);
      mediaQuery.removeEventListener("change", handleSystemThemeChanged);
    };
  }, [preference]);

  return (
    <ThemeProfileContext.Provider value={{ preference, writable, saving, error, selectTheme }}>
      {children}
    </ThemeProfileContext.Provider>
  );
}
