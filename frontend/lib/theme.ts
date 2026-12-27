const LEGACY_THEME_STORAGE_KEY = "investor:theme-preference";
export const THEME_STORAGE_KEY = "investment-engine:theme-preference";
export const THEME_CHANGED_EVENT = "investment-engine:theme-preference-changed";

export const THEME_PREFERENCES = ["light", "dark", "system"] as const;
export type ThemePreference = (typeof THEME_PREFERENCES)[number];

export function isThemePreference(value: unknown): value is ThemePreference {
  return typeof value === "string" && THEME_PREFERENCES.includes(value as ThemePreference);
}

export function getStoredThemePreference(): ThemePreference | null {
  if (typeof window === "undefined") {
    return null;
  }

  try {
    const storedTheme =
      window.localStorage.getItem(THEME_STORAGE_KEY) ??
      window.localStorage.getItem(LEGACY_THEME_STORAGE_KEY);
    return isThemePreference(storedTheme) ? storedTheme : null;
  } catch {
    // Browser privacy policies can disable local storage. Account sync must
    // still work, with the current session's theme held in React state.
    return null;
  }
}

/** Respect a locally selected theme while profile writes are unavailable, and
 * do not let a delayed profile read overwrite a newer browser selection. */
export function resolveLoadedThemePreference(
  serverTheme: unknown,
  preferencesWritable: boolean | undefined,
  storedAtRequest: ThemePreference | null,
  storedNow: ThemePreference | null,
): ThemePreference | null {
  if (storedNow && (preferencesWritable === false || storedNow !== storedAtRequest)) {
    return storedNow;
  }
  return isThemePreference(serverTheme) ? serverTheme : storedNow;
}

export function resolveThemePreference(preference: ThemePreference): "light" | "dark" {
  if (preference !== "system") {
    return preference;
  }

  if (typeof window === "undefined") {
    return "light";
  }

  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyThemePreference(preference: ThemePreference) {
  if (typeof document === "undefined") {
    return;
  }

  const resolvedTheme = resolveThemePreference(preference);
  document.documentElement.classList.toggle("dark", resolvedTheme === "dark");
  document.documentElement.style.colorScheme = resolvedTheme;
}

export function persistThemePreference(preference: ThemePreference) {
  if (typeof window === "undefined") {
    return;
  }

  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, preference);
    window.localStorage.removeItem(LEGACY_THEME_STORAGE_KEY);
  } catch {
    console.warn("Browser theme storage is unavailable.");
  }
  window.dispatchEvent(new CustomEvent(THEME_CHANGED_EVENT, { detail: preference }));
}
